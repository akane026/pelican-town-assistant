"""Runtime model transport, bounded call accounting and per-instance request logs.

Only budget reservation holds the process lock; HTTP calls may run concurrently.
An attempted HTTP call consumes a slot even on failure. No automatic retries.
"""
from __future__ import annotations

import base64
import http.client
import json
import math
import re
import time
import uuid
from pathlib import Path
from typing import Mapping, Protocol
from urllib.parse import urlsplit

import httpx
from dotenv import dotenv_values
from filelock import FileLock

from .core import ARTIFACTS, ROOT, ValidationError, digest, now, write
from .public_https import NonPublicAddress, public_https_connection

CHATECNU_BASE_URL = 'https://chat.ecnu.edu.cn/open/api/v1'
OPENAI_BASE_URL = 'https://api.openai.com/v1'
MAX_RESPONSE_BYTES = 8 * 1024 * 1024


def custom_api_base(value):
    if not isinstance(value, str) or len(value) > 2048 or any(ord(ch) <= 32 or ord(ch) == 127 for ch in value):
        raise ValidationError('INVALID_MODEL_BASE_URL')
    try:
        parsed = urlsplit(value)
        host = (parsed.hostname or '').encode('idna').decode('ascii')
        if (parsed.scheme != 'https' or not re.fullmatch(r'[a-zA-Z0-9.-]+', host)
                or '.' not in host or parsed.port not in (None, 443)
                or parsed.username is not None or '?' in value or '#' in value
                or not re.fullmatch(r'[a-zA-Z0-9._~/-]*', parsed.path)):
            raise ValueError()
        path = parsed.path.rstrip('/').removesuffix('/chat/completions').rstrip('/')
        return f'https://{host}{path}'
    except (ValueError, UnicodeError):
        raise ValidationError('INVALID_MODEL_BASE_URL') from None


class ModelProvider(Protocol):
    config: Mapping[str, str | None]

    def call(self, model, messages, *, label, **options) -> dict: ...

    def image_content(self, path) -> dict: ...


class ChatCompletions:
    def __init__(self, *, config=None, logbase=None, initial_calls=0):
        if config is None:
            defaults=dict(dotenv_values(ROOT / '.env.example'))
            defaults.pop('CHATECNU_API_KEY',None)
            config={**defaults,**dotenv_values(ROOT / '.env')}
        self.config = dict(config)
        self.logbase = Path(logbase) if logbase is not None else ARTIFACTS / 'model'
        if type(initial_calls) is not int or initial_calls < 0:
            raise ValueError('initial_calls must be a nonnegative integer')
        self.initial_calls = initial_calls
        self.key = self.config.get('CHATECNU_API_KEY') or ''
        self.url = (self.config.get('CHATECNU_BASE_URL') or '').rstrip('/')
        if self.url not in (CHATECNU_BASE_URL, OPENAI_BASE_URL):
            self.url = custom_api_base(self.url)
        value = str(self.config.get('CHATECNU_MAX_CALLS') or '0').strip().lower()
        self.limit = math.inf if value == 'unlimited' else int(value)
        if self.limit < 0:
            raise ValueError('CHATECNU_MAX_CALLS must be nonnegative')

    def request(self, payload):
        headers = {'Authorization': 'Bearer ' + self.key}
        if self.url in (CHATECNU_BASE_URL, OPENAI_BASE_URL):
            with httpx.Client(timeout=httpx.Timeout(90, connect=15), follow_redirects=False) as client:
                response = client.post(self.url + '/chat/completions', headers=headers, json=payload)
                return response.status_code, response.json() if response.status_code == 200 else None

        endpoint = urlsplit(self.url)
        with public_https_connection(endpoint.hostname, timeout=90) as connection:
            connection.request(
                'POST', endpoint.path + '/chat/completions', body=json.dumps(payload).encode(),
                headers={**headers, 'Content-Type': 'application/json', 'Accept-Encoding': 'identity'},
            )
            response = connection.getresponse()
            if response.status != 200:
                return response.status, None
            content = response.read(MAX_RESPONSE_BYTES + 1)
            if len(content) > MAX_RESPONSE_BYTES:
                raise ValueError('MODEL_RESPONSE_TOO_LARGE')
            return response.status, json.loads(content)

    def call(self, model, messages, *, label, **options):
        if not self.key:
            return {'label': label, 'status': 'BLOCKED', 'reason': 'API_KEY_MISSING'}
        ledger = self.logbase / 'logs' / 'api_budget.json'
        ledger.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(ledger.with_suffix('.lock')):
            state = json.loads(ledger.read_text(encoding='utf-8')) if ledger.exists() else {'calls': self.initial_calls, 'initial_legacy_calls': self.initial_calls}
            if state['calls'] >= self.limit:
                return {'label': label, 'status': 'BLOCKED', 'reason': 'CALL_LIMIT'}
            state['calls'] += 1
            write(ledger, state)
        request = {'model': model, 'messages': messages, 'stream': False,
                   'max_tokens': int(self.config.get('CHATECNU_MAX_OUTPUT_TOKENS') or 1024), **options}
        if self.url == OPENAI_BASE_URL:
            request['max_completion_tokens'] = request.pop('max_tokens')
            request.pop('temperature', None)
        result = {'request_id': str(uuid.uuid4()), 'label': label, 'model_requested': model, 'at': now(), 'call_number': state['calls'],
                  'fixture': False, 'request_sha256': digest(json.dumps(request, sort_keys=True).encode())}
        start = time.monotonic()
        try:
            status, data = self.request(request)
            result['http_status'] = status
            if status != 200:
                result.update(status='API_ERROR', reason='HTTP_' + str(status))
            else:
                choice = data.get('choices', [{}])[0]
                msg = choice.get('message', {})
                # Only final answer / tool arguments, never provider hidden reasoning.
                result.update(status='OK', model_returned=data.get('model'), usage=data.get('usage'),
                              finish_reason=choice.get('finish_reason'), content=msg.get('content'),
                              tool_calls=msg.get('tool_calls'))
        except NonPublicAddress:
            result.update(status='BLOCKED', reason='MODEL_ENDPOINT_NOT_PUBLIC')
        except (httpx.HTTPError, http.client.HTTPException, OSError, ValueError, KeyError, IndexError,
                AttributeError, TypeError) as exc:
            result.update(status='ERROR', reason=type(exc).__name__)
        result['latency_seconds'] = round(time.monotonic() - start, 3)
        # Defensive redaction even if a provider unexpectedly echoes a credential.
        result = json.loads(json.dumps(result, ensure_ascii=False).replace(self.key, '[REDACTED]'))
        log_name = 'chatecnu' if self.url == CHATECNU_BASE_URL else 'chat-completions'
        write(self.logbase / 'logs' / log_name / (result['request_id'] + '.json'), result)
        return result

    def image_content(self, path):
        path = Path(path)
        mime = 'image/png' if path.suffix == '.png' else 'image/webp' if path.suffix == '.webp' else 'image/jpeg'
        return {'type': 'image_url', 'image_url': {'url': 'data:' + mime + ';base64,' + base64.b64encode(path.read_bytes()).decode()}}


class ChatECNU(ChatCompletions):
    """Keep CLI runs restricted to the configured campus service."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        if self.url != CHATECNU_BASE_URL:
            raise ValueError('Unexpected API host; explicit configuration required')

