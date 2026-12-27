"""Loopback-only workbench. Browser writes require same-origin and a session token."""
from __future__ import annotations
import base64,json,mimetypes,secrets,threading,traceback
from dotenv import dotenv_values
from filelock import FileLock, Timeout
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlparse,parse_qs,unquote
from .core import *
from .knowledge import Snapshot, publish, snapshot_manifest
from .state import TaskStore
from .agent import Agent
from .model import ModelClient
from .providers import CHATECNU_BASE_URL, OPENAI_BASE_URL, ChatCompletions, custom_api_base
from .library import LibraryStore
from .auth import AuthStore
from .online_vision import ImageStore,VisualMatcher
from .retrieval import Retriever
from .alignment_labels import eligible_alignment
from .capabilities import snapshot_quarantined_ids
from .normalization import schema_hold
from .rules import RULES,rule_audit,record_rule_review,rule_fingerprint,dependencies

FRONTEND_DIST = ROOT / 'web' / 'dist'
TASK_HISTORY_ROUTES = {'/api/task', '/api/export'}


def browser_model_client(api_key, connection=None):
    """Isolate each turn's browser credential; never fall back to the disk key."""
    if not api_key:
        raise ValidationError('API_KEY_REQUIRED')
    if not isinstance(api_key, str) or len(api_key) > 512 or any(not 33 <= ord(c) <= 126 for c in api_key):
        raise ValidationError('INVALID_API_KEY')
    config = {**dotenv_values(ROOT / '.env.example'), **dotenv_values(ROOT / '.env')}
    config['CHATECNU_BASE_URL'] = CHATECNU_BASE_URL
    if connection is not None:
        if not isinstance(connection, dict):
            raise ValidationError('INVALID_MODEL_CONNECTION')
        provider = connection.get('provider')
        if provider == 'chatecnu':
            config['CHATECNU_BASE_URL'] = CHATECNU_BASE_URL
        elif provider == 'openai':
            config['CHATECNU_BASE_URL'] = OPENAI_BASE_URL
        elif provider == 'custom':
            config['CHATECNU_BASE_URL'] = custom_api_base(connection.get('baseUrl'))
        else:
            raise ValidationError('INVALID_MODEL_CONNECTION')

        model = connection.get('model', '')
        vision_model = connection.get('visionModel', '')
        for value in (model, vision_model):
            if (not isinstance(value, str) or len(value) > 200
                    or any(not 33 <= ord(ch) <= 126 for ch in value)):
                raise ValidationError('INVALID_MODEL_NAME')
        if provider != 'chatecnu' and not model:
            raise ValidationError('MODEL_NAME_REQUIRED')
        if model:
            config['CHATECNU_MODEL'] = model
        if vision_model or model:
            config['CHATECNU_VISION_MODEL'] = vision_model or model
    config['CHATECNU_API_KEY'] = api_key
    legacy_ledger = ROOT / 'verification/logs/api_budget.json'
    initial = read(legacy_ledger).get('calls', 0) if legacy_ledger.exists() else 0
    return ModelClient(provider=ChatCompletions(config=config, initial_calls=initial))


def frontend_file(request_path):
    """Serve the React build without exposing source, secrets or parent paths."""
    relative = unquote(request_path).lstrip('/')
    root = FRONTEND_DIST.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        return None
    if candidate.is_file():
        return candidate
    # Only application routes receive the SPA shell; missing assets stay 404.
    route = relative.split('/')[0]
    if not relative or route in {'chat', 'graph', 'plans', 'knowledge', 'library', 'login'}:
        if '.' not in relative and (root / 'index.html').is_file():
            return root / 'index.html'
    return None

class Workbench:
    def __init__(self):
        self.token=secrets.token_urlsafe(32);self.tasks=TaskStore();self.images=ImageStore();self.jobs={};self.lock=threading.Lock()
        self.library = LibraryStore()
    def snapshot(self):return Snapshot(allow_candidate=True)
    def reviews(self,s):
        p=DATA/'reviews'/(s.id+'.json')
        return read(p) if p.exists() else {'snapshot_id':s.id,'decisions':[]}
    def task_snapshot(self,t):return Snapshot(t['snapshot_id'],allow_candidate=t['execution_mode']!='released')
    def chat(self,task_id,message,*,api_key=None,model_connection=None):
        if not isinstance(message,str) or not message.strip() or len(message)>12000:raise ValidationError('MESSAGE_LIMIT')
        client = browser_model_client(api_key, model_connection)
        with self.lock:
            if task_id in self.jobs and self.jobs[task_id].is_alive():raise ValidationError('TASK_BUSY')
            generation_id = self.tasks.queue_generation(task_id, message)

            def run():
                error_code = None
                try:
                    Agent(self.tasks, client=client).run(task_id, message, generation_id=generation_id)
                except Exception as exc:
                    error_code = type(exc).__name__
                    write(ARTIFACTS/'server_errors'/(task_id+'.json'),{'type':error_code,'traceback':traceback.format_exc().replace(api_key, '[REDACTED]')})
                finally:
                    client.client.key = ''
                    client.client.config.pop('CHATECNU_API_KEY', None)
                    self.tasks.finish_generation(task_id, generation_id, error_code=error_code)

            job = threading.Thread(target=run, daemon=True)
            self.jobs[task_id] = job
            try:
                job.start()
            except RuntimeError as exc:
                self.jobs.pop(task_id)
                self.tasks.finish_generation(task_id, generation_id, error_code='WORKER_START_FAILED')
                raise ValidationError('WORKER_START_FAILED') from exc
        return {'status':'ACCEPTED','task_id':task_id}
    def get(self,path,q):
        if path == '/api/library':
            result = self.library.list(q.get('q', ''), q.get('kind', ''), q.get('offset', 0))
            self.add_build_status(result['items'])
            return result
        if path == '/api/library/source':
            source = self.library.get(q['id'])
            self.add_build_status([source])
            return source
        if path=='/api/bootstrap':
            try:
                manifest=snapshot_manifest(allow_candidate=True)
            except ValidationError as exc:
                if str(exc)!='NO_RELEASED_SNAPSHOT':raise
                manifest=None
            return {'csrf':self.token,'snapshot':manifest,'released':read(DATA/'current.json') if (DATA/'current.json').exists() else None,
                    'knowledge_status':'AVAILABLE' if manifest else 'MISSING',
                    'tasks':self.tasks.list(),'rules':[{**r,'audit':rule_audit(k)} for k,r in RULES.items()],
                    'execution_modes':['candidate_diagnostic','released'],'server':'loopback-only'}
        if path=='/api/evaluations':
            return {p.stem:read(p) for p in (ARTIFACTS/'evaluation').glob('*summary.json')}
        if path in TASK_HISTORY_ROUTES:
            task_id = q['id']
            history = self.tasks.history(task_id)
            if path == '/api/task':
                return {**history, 'running': bool(history['task'].get('generation'))}
            return self.export_history(history, q.get('format'))
        task = self.tasks.get(q['task_id']) if q.get('task_id') else None
        s = self.task_snapshot(task) if task else self.snapshot()
        if path=='/api/capabilities':
            from .capabilities import assess_capabilities
            if task is None:
                raise ValidationError('TASK_ID_REQUIRED')
            t=task;params=t['inputs'];specs=[]
            for rid,rule in RULES.items():
                dep=dependencies(rid,params,s.domain)
                requirements=[{'input':key} for key in rule['inputs']]+[{'rule':{'id':rid,'fingerprint':rule_fingerprint(rid)}}]
                requirements += [{'selector':selector} for selector in dep['selectors']]
                if dep.get('dependency_discovery_incomplete'):requirements.append({'input':'resolved_growth_target'})
                specs.append({'id':rid,'description':rule['description'],'dependencies':{'all':requirements}})
            return assess_capabilities(s.domain,specs,rule_reviews={rid:rule_audit(rid) for rid in RULES},params=params,snapshot_id=s.id,task_revision=t['revision'])
        if path=='/api/search':return {'entities':Retriever(s).resolve(q.get('q',''))}
        if path=='/api/graph':
            eid=q.get('id');blocked=snapshot_quarantined_ids(s)
            rels=[r for r in s.domain['relations'] if r['id'] not in blocked and (not eid or eid in (r['subject'],r['object']))][:46]
            truncated=len(rels)>45
            rels=rels[:45]
            ids={x for r in rels for x in (r['subject'],r['object'])}
            if eid in s.records['entities']:ids.add(eid)
            return {'nodes':[s.records['entities'][x] for x in ids],'edges':rels,'snapshot_id':s.id,'truncated':truncated}
        if path=='/api/record':
            rid=q['id'];record=next((s.records[k][rid] for k in s.records if rid in s.records[k]),None)
            if not record:raise ValidationError('UNKNOWN_RECORD')
            quarantined=rid in snapshot_quarantined_ids(s) or (rid in s.records['alignments'] and not eligible_alignment(s,record))
            aligns=[a for a in s.domain['alignments'] if a['id']==rid or (a['target_id']==rid and eligible_alignment(s,a))]
            region_ids={i for a in aligns for i in a['region_ids']}
            regions=[s.records['regions'][i] for i in region_ids]
            assets=[s.records['assets'][i] for i in {r['asset_id'] for r in regions}]
            obsids={a['observation_id'] for a in aligns if a.get('observation_id')}
            sources=([record] if rid in s.records['evidence'] else [s.records['evidence'][i] for i in record.get('evidence_ids',[])])
            kind=next(k for k in s.records if rid in s.records[k])
            return {'snapshot_id':s.id,'record':record,'evidence':sources,'quarantined':quarantined,'schema_hold':schema_hold(kind,record),
                    'alignments':aligns,'regions':regions,'assets':assets,'observations':[s.records['observations'][i] for i in obsids]}
        if path=='/api/review':
            decisions={x['id']:x for x in self.reviews(s)['decisions']};kind=q.get('kind','alignments');kind=kind if kind in ('facts','relations','alignments') else 'alignments'
            items=s.domain[kind];needle=q.get('q','').lower();items=[r for r in items if needle in canonical(r).lower()]
            blocked=snapshot_quarantined_ids(s)
            held=[r for r in items if r['id'] in blocked]
            if q.get('quarantined')=='1':items=held
            offset=max(0,int(q.get('offset',0)))
            return {'snapshot_id':s.id,'kind':kind,'total':len(items),'offset':offset,'quarantined_count':len(held),
                    'items':[{'record':r,'decision':decisions.get(r['id']),'quarantined':r['id'] in blocked} for r in items[offset:offset+30]],
                    'decisions_count':len(decisions),'quality':read(s.directory/'quality.json')}
        raise ValidationError('ROUTE_NOT_FOUND')

    @staticmethod
    def export_history(history, output_format):
        if output_format != 'md':
            return history
        task = history['task']
        lines = ['# 星露谷助手任务导出', '', f'模式：{task["execution_mode"]}',
                 f'快照：{task["snapshot_id"]}', f'任务版本：{task["revision"]}', '']
        for message in history['messages']:
            body = message['content']
            lines += [f'## {message["role"]}', '',
                      body if isinstance(body, str) else body.get('answer_text', canonical(body)), '']
            if message['role'] == 'assistant' and isinstance(body, dict):
                for row in body.get('calculation_details', []):
                    lines += ['### 计算过程 · ' + row['title'], '', *['- ' + line for line in row['lines']], '']
                    lines += [f'- 依据 {i} `{rid}`' for i, rid in enumerate(body.get('claim_evidence_refs', []), 1)
                              if rid in row['record_ids']]
                    lines += ['- 原文记录 ' + '、'.join(row['evidence_ids']), '']
        lines += ['## 工具与证据记录', '', '```json', json.dumps(history['events'], ensure_ascii=False, indent=2), '```']
        return '\n'.join(lines)
    def add_build_status(self, sources):
        if sources:
            from .library_build import library_build_status
            try:
                by_id = library_build_status(source_rows=sources, library=self.library)['sources']
            except (OSError, ValueError, KeyError):
                # The editable library is still readable if a candidate needs repair.
                for source in sources:
                    source['status'] = 'snapshot_unavailable'
            else:
                for source in sources:
                    source['status'] = by_id[source['id']]['status']

    def post(self,path,d,*,api_key=None):
        if path == '/api/library/build':
            from .library_build import build_library_sources
            sources = d.get('sources')
            if not isinstance(sources, list) or not 1 <= len(sources) <= 32:
                raise ValidationError('LIBRARY_BUILD_SELECTION')
            revisions = {}
            for source in sources:
                if not isinstance(source, dict):
                    raise ValidationError('LIBRARY_BUILD_SELECTION')
                key, revision = source.get('id'), source.get('revision')
                if not isinstance(key, str) or not key or key in revisions or type(revision) is not int or revision < 1:
                    raise ValidationError('LIBRARY_BUILD_SELECTION')
                revisions[key] = revision
            report = build_library_sources(list(revisions), library=self.library,
                                          expected_revisions=revisions, activate=True)
            return {key: report[key] for key in ('snapshot_id', 'sources', 'activated', 'idempotent_reuse')}
        if path == '/api/library/create':
            return self.library.create(d)
        if path == '/api/library/update':
            return self.library.update(d['id'], d['revision'], d['title'], d['content'])
        if path == '/api/library/delete':
            return self.library.delete(d['id'], d['revision'])
        if path=='/api/task':
            mode=d.get('mode','candidate_diagnostic')
            if mode not in ('candidate_diagnostic','released'):raise ValidationError('INVALID_MODE')
            s=Snapshot(allow_candidate=mode!='released');return self.tasks.create(s.id,mode)
        if path=='/api/chat':
            return self.chat(d['task_id'], d['message'], api_key=api_key,
                             model_connection=d.get('model_connection'))
        if path=='/api/cancel':
            t=self.tasks.get(d['task_id']);return self.tasks.cancel(t['task_id'],d.get('revision',t['revision']))
        if path=='/api/state':return self.tasks.update(d['task_id'],d['revision'],d['fields'],source='user_ui',quote=d.get('quote','explicit workbench input'))
        if path=='/api/upload':
            t=self.tasks.get(d['task_id']);r=self.images.upload(base64.b64decode(d['data'],validate=True),t['task_id'])
            uploads={x['image_id']:x for x in t['uploaded_images']};uploads[r['image_id']]=r
            self.tasks.save_runtime(t['task_id'],t['revision'],uploaded_images=list(uploads.values()));return r
        if path=='/api/region':
            t=self.tasks.get(d['task_id'])
            kind=d.get('kind','item')
            if kind not in ('item','stage'):raise ValidationError('UNKNOWN_VISION_KIND')
            regions={x['region_id']:x for x in t['selected_regions']}
            if d.get('replace_region_id'):
                if d['replace_region_id'] not in regions:raise ValidationError('UNKNOWN_REGION')
                del regions[d['replace_region_id']]
            r=self.images.region(d['image_id'],t['task_id'],d['bbox'])
            if 'kind' in d:r['kind']=kind
            match=VisualMatcher(self.task_snapshot(t)).match(ROOT/r['path'],kind)
            regions[r['region_id']]=r
            t=self.tasks.invalidate(t['task_id'],d.get('revision',t['revision']),reason='regions_changed',selected_regions=list(regions.values()))
            return {'region':r,'task_revision':t['revision'],'match':match}
        if path=='/api/confirm':
            t=self.tasks.get(d['task_id']);s=self.task_snapshot(t)
            if not any(x['region_id']==d['region_id'] for x in t['selected_regions']):raise ValidationError('UNKNOWN_REGION')
            if d.get('entity_id') not in s.records['entities']:raise ValidationError('UNKNOWN_ENTITY_USE_SEARCH')
            confirmed=dict(t['inputs'].get('confirmed_entities',{}));confirmed[d['region_id']]={'entity_id':d['entity_id'],'quantity':d.get('quantity'),'quality':d.get('quality'),'source':'user_confirmation','candidate_override':True}
            return self.tasks.update(t['task_id'],d['revision'],{'confirmed_entities':confirmed},source='user_ui')
        if path=='/api/review':
            s=self.snapshot()
            if d.get('snapshot_id')!=s.id:raise ValidationError('REVIEW_SNAPSHOT_MISMATCH')
            if not any(d['id'] in s.records[k] for k in ('facts','relations','alignments')):raise ValidationError('UNKNOWN_REVIEW_RECORD')
            if d.get('action') not in ('approve','reject','defer') or not str(d.get('reason','')).strip():raise ValidationError('REVIEW_REASON_REQUIRED')
            if d['action']=='approve' and d['id'] in snapshot_quarantined_ids(s):
                raise ValidationError('QUARANTINED_EVIDENCE')
            review=self.reviews(s);record={'id':d['id'],'action':d['action'],'reason':d['reason'],'actor':'local_user','at':now(),'via':'same_origin_workbench','reviewer_id':d.get('reviewer_id')}
            review['decisions']=[x for x in review['decisions'] if x['id']!=record['id']]+[record];write(DATA/'reviews'/(s.id+'.json'),review)
            append(ARTIFACTS/'review/actions.jsonl',{'snapshot_id':s.id,**record});return record
        if path=='/api/publish':
            s=self.snapshot()
            if d.get('snapshot_id')!=s.id:raise ValidationError('REVIEW_SNAPSHOT_MISMATCH')
            return publish(s.id,self.reviews(s))
        if path=='/api/rule-review':return record_rule_review(d['rule_id'],d['action'],d['reason'])
        raise ValidationError('ROUTE_NOT_FOUND')
    def image(self,q):
        if q.get('kind')=='upload':return ROOT/self.images.get(q['id'],q['task_id'])['path']
        s=self.task_snapshot(self.tasks.get(q['task_id'])) if q.get('task_id') else self.snapshot();r=s.records['assets'].get(q.get('id'))
        if not r:raise ValidationError('UNKNOWN_ASSET')
        return contained(ROOT/r['path'])

def make_server(host='127.0.0.1',port=8765):
    if host not in ('127.0.0.1','localhost'):raise ValidationError('LOOPBACK_ONLY')
    app=Workbench();auth=AuthStore();login_attempts=[];login_lock=threading.Lock()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*a):pass
        def reply(self,status,body,ctype='application/json; charset=utf-8',cookie=None):
            data=body if isinstance(body,bytes) else (body if isinstance(body,str) else canonical(body)).encode()
            self.send_response(status);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(data)))
            self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
            # React Flow and Radix position elements with inline styles. Scripts
            # remain same-origin only; no inline JavaScript is allowed.
            self.send_header('Content-Security-Policy',"default-src 'self'; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline'; script-src 'self'; connect-src 'self'; frame-ancestors 'none'; object-src 'none'; base-uri 'self'")
            if cookie:self.send_header('Set-Cookie',cookie)
            try:
                self.end_headers()
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                # Navigation can cancel an in-flight image. A second HTTP reply
                # would fail on the same socket, even for an otherwise valid GET.
                self.close_connection = True
        def safe_host(self):
            return self.headers.get('Host','') in (f'127.0.0.1:{self.server.server_port}',f'localhost:{self.server.server_port}')
        def authorize(self,path,values,write=False):
            user=auth.user(self.headers.get('Cookie'))
            if not user:
                self.reply(401,{'error':'AUTH_REQUIRED'});return None
            if path in {'/api/review','/api/publish','/api/rule-review','/api/evaluations','/api/library/build'} and user['role']!='admin':
                self.reply(403,{'error':'ADMIN_REQUIRED'});return None
            tid = values['id'] if not write and path in TASK_HISTORY_ROUTES else values.get('task_id')
            if tid and not auth.allowed('task',tid,user):
                self.reply(403,{'error':'RESOURCE_DENIED'});return None
            if write and path in {'/api/library/update','/api/library/delete'} and not auth.allowed('source',values.get('id'),user):
                self.reply(403,{'error':'RESOURCE_DENIED'});return None
            return user
        def do_GET(self):
            if not self.safe_host():return self.reply(403,{'error':'HOST_DENIED'})
            p = urlparse(self.path)
            q = {key: values[0] for key, values in parse_qs(p.query).items()}
            try:
                if p.path=='/api/auth':
                    return self.reply(200,{'user':auth.user(self.headers.get('Cookie')),'setup':auth.needs_setup(),'csrf':app.token})
                if p.path in TASK_HISTORY_ROUTES:
                    task_id = q.pop('task_id', None)
                    if q.get('id') and task_id and q['id'] != task_id:
                        raise ValidationError('TASK_ID_MISMATCH')
                    q['id'] = q.get('id') or task_id
                user=None
                if p.path.startswith('/api/'):
                    user=self.authorize(p.path,q)
                    if not user:return
                    if p.path in TASK_HISTORY_ROUTES and not q['id']:
                        raise ValidationError('TASK_ID_REQUIRED')
                if p.path=='/api/image':
                    f=app.image(q);return self.reply(200,f.read_bytes(),mimetypes.guess_type(f.name)[0] or 'image/png')
                if p.path.startswith('/api/'):
                    r=app.get(p.path,q)
                    if p.path == '/api/library/source':
                        r['can_edit'] = auth.allowed('source', r['id'], user)
                    if p.path=='/api/bootstrap':
                        r['tasks']=[t for t in r['tasks'] if auth.allowed('task',t['task_id'],user)]
                        if user['role']!='admin':r['rules']=[]
                    return self.reply(200,r,'text/markdown; charset=utf-8' if isinstance(r,str) else 'application/json; charset=utf-8')
                if not (FRONTEND_DIST / 'index.html').is_file():
                    return self.reply(503, '前端尚未构建。请在 web 目录运行 npm ci 和 npm run build，然后刷新。', 'text/plain; charset=utf-8')
                f = frontend_file(p.path)
                if f is None:
                    return self.reply(404, {'error': 'NOT_FOUND'})
                ctype = {'.js': 'text/javascript', '.css': 'text/css', '.html': 'text/html'}.get(f.suffix)
                self.reply(200, f.read_bytes(), (ctype or mimetypes.guess_type(f.name)[0] or 'application/octet-stream'))
            except (ValueError,KeyError,OSError) as exc:self.reply(400,{'error':str(exc)[:250],'type':type(exc).__name__})
        def do_POST(self):
            origin=self.headers.get('Origin');allowed={f'http://127.0.0.1:{self.server.server_port}',f'http://localhost:{self.server.server_port}'}
            if not self.safe_host() or origin not in allowed or not secrets.compare_digest(self.headers.get('X-CSRF-Token',''),app.token):return self.reply(403,{'error':'ORIGIN_OR_CSRF_DENIED'})
            try:
                size=int(self.headers.get('Content-Length','0'))
                if not 0<size<=14_000_000:raise ValidationError('REQUEST_LIMIT')
                d=json.loads(self.rfile.read(size))
                if not isinstance(d,dict):raise ValidationError('JSON_OBJECT_REQUIRED')
                authorization = self.headers.get('Authorization', '')
                api_key = authorization[7:] if authorization.startswith('Bearer ') else None
                path=urlparse(self.path).path
                if path in {'/api/auth/login','/api/auth/register'}:
                    import time
                    with login_lock:
                        login_attempts[:]=[t for t in login_attempts if time.monotonic()-t<60]
                        if len(login_attempts)>=20:return self.reply(429,{'error':'尝试次数过多，请一分钟后重试'})
                        login_attempts.append(time.monotonic())
                    if path!='/api/auth/login':auth.register(d.get('username'),d.get('password'),setup=False)
                    token=auth.login(d.get('username'),d.get('password'))
                    return self.reply(200,{'status':'OK'},cookie=f'pelican_session={token}; HttpOnly; SameSite=Strict; Path=/; Max-Age=604800')
                user=self.authorize(path,d,write=True)
                if not user:return
                if path=='/api/auth/logout':
                    auth.logout(self.headers.get('Cookie'))
                    return self.reply(200,{'status':'OK'},cookie='pelican_session=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0')
                if path=='/api/review':d['reviewer_id']=user['id']
                result=app.post(path,d,api_key=api_key)
                if path=='/api/task':auth.own('task',result['task_id'],user)
                if path=='/api/library/create':auth.own('source',result['id'],user)
                self.reply(200,result)
            except (ValueError,KeyError,TypeError,OSError) as exc:self.reply(400,{'error':str(exc)[:250],'type':type(exc).__name__})
    server=ThreadingHTTPServer((host,port),Handler);server.app=app;return server

def serve(host='127.0.0.1',port=8765):
    runtime = DATA / 'runtime'
    runtime.mkdir(parents=True, exist_ok=True)
    try:
        with FileLock(str(runtime / '.workbench.lock'), timeout=0):
            with make_server(host, port) as server:
                server.app.tasks.recover_interrupted_generations()
                print(f'Workbench: http://{host}:{server.server_port}', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
    except Timeout as exc:
        raise ValidationError('WORKBENCH_ALREADY_RUNNING') from exc
