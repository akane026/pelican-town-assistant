import { useSyncExternalStore } from 'react';
import { accountStorageKey } from './account';

export const CREDENTIAL_KEY = 'pelican:chatecnu-key:v1';

export const modelServices = {
  chatecnu: { label: 'ChatECNU', baseUrl: 'https://chat.ecnu.edu.cn/open/api/v1' },
  openai: { label: 'OpenAI', baseUrl: 'https://api.openai.com/v1' },
  custom: { label: '自定义（OpenAI 兼容）', baseUrl: '' },
} as const;

export type ModelService = keyof typeof modelServices;
type ModelConnection = {
  provider: ModelService;
  baseUrl: string;
  model: string;
  visionModel: string;
};
export type ModelSettings = ModelConnection & { apiKey: string };

export function newModelSettings(provider: ModelService = 'chatecnu'): ModelSettings {
  return {
    provider,
    baseUrl: modelServices[provider].baseUrl,
    model: '',
    visionModel: '',
    apiKey: '',
  };
}

const listeners = new Set<() => void>();
const validKey = /^[\x21-\x7e]{1,512}$/;
const validModel = /^[\x21-\x7e]{0,200}$/;

function readStoredSettings() {
  try {
    return localStorage.getItem(accountStorageKey(CREDENTIAL_KEY)) ?? '';
  } catch {
    return '';
  }
}

function parseSettings(stored: string): ModelSettings {
  const defaults = newModelSettings();
  // Existing accounts saved only the ChatECNU key under this storage key.
  if (validKey.test(stored) && !stored.startsWith('{"provider":')) {
    return { ...defaults, apiKey: stored };
  }
  try {
    const data = JSON.parse(stored);
    if (
      (data?.provider === 'chatecnu' ||
        data?.provider === 'openai' ||
        data?.provider === 'custom') &&
      typeof data.baseUrl === 'string' &&
      typeof data.model === 'string' &&
      typeof data.visionModel === 'string' &&
      typeof data.apiKey === 'string'
    ) {
      return { ...data, apiKey: validKey.test(data.apiKey) ? data.apiKey : '' };
    }
  } catch {
    // Missing or corrupt local storage falls back to the default connection.
  }
  return defaults;
}

function subscribe(listener: () => void) {
  listeners.add(listener);
  const onStorage = (event: StorageEvent) => {
    if (
      event.storageArea === localStorage &&
      (event.key === accountStorageKey(CREDENTIAL_KEY) || event.key === null)
    ) {
      listener();
    }
  };
  window.addEventListener('storage', onStorage);
  return () => {
    listeners.delete(listener);
    window.removeEventListener('storage', onStorage);
  };
}

export function hasApiKey() {
  return Boolean(parseSettings(readStoredSettings()).apiKey);
}

export function useModelSettings() {
  return parseSettings(useSyncExternalStore(subscribe, readStoredSettings));
}

export function useHasApiKey() {
  return Boolean(useModelSettings().apiKey);
}

function customBaseUrl(value: string) {
  try {
    // Validate the entered text as well as the normalized URL.
    if (value.length > 2048 || !/^https:\/\/[^\s?#\\]+$/i.test(value)) throw new Error();
    const url = new URL(value);
    if (
      url.username ||
      url.password ||
      url.port ||
      !url.hostname.includes('.') ||
      !/^[a-z0-9._~/-]*$/i.test(url.pathname)
    )
      throw new Error();
    const path = url.pathname.replace(/\/+$/, '').replace(/\/chat\/completions$/, '');
    return url.origin + path.replace(/\/+$/, '');
  } catch {
    throw new Error('请输入公开的 HTTPS API 地址，例如 https://api.example.com/v1');
  }
}

function connectionFields(settings: ModelSettings): ModelConnection {
  const { provider } = settings;
  const model = settings.model.trim();
  const visionModel = settings.visionModel.trim();
  if (!validModel.test(model) || !validModel.test(visionModel)) {
    throw new Error('模型名称不能包含空格，且最多 200 个字符');
  }
  if (provider !== 'chatecnu' && !model) throw new Error('请输入文本模型名称');
  return {
    provider,
    baseUrl:
      provider === 'custom'
        ? customBaseUrl(settings.baseUrl.trim())
        : modelServices[provider].baseUrl,
    model,
    visionModel,
  };
}

export function saveModelSettings(settings: ModelSettings) {
  const apiKey = settings.apiKey.trim();
  if (apiKey && !validKey.test(apiKey)) {
    throw new Error('密钥格式不正确，请检查是否包含空格或多余字符。');
  }
  const connection = connectionFields(settings);
  const useLegacyFormat =
    connection.provider === 'chatecnu' && !connection.model && !connection.visionModel;
  const value = useLegacyFormat ? apiKey : JSON.stringify({ ...connection, apiKey });
  try {
    if (value) localStorage.setItem(accountStorageKey(CREDENTIAL_KEY), value);
    else localStorage.removeItem(accountStorageKey(CREDENTIAL_KEY));
  } catch {
    throw new Error('浏览器无法保存或清除密钥，请检查网站存储权限或可用空间。');
  }
  listeners.forEach((listener) => listener());
}

export function setApiKey(apiKey: string) {
  saveModelSettings({ ...parseSettings(readStoredSettings()), apiKey });
}

export function requireModelSettings() {
  const settings = parseSettings(readStoredSettings());
  if (!settings.apiKey) throw new Error('请先在「设置 → 模型连接」中填写 API 密钥。');
  return { apiKey: settings.apiKey, connection: connectionFields(settings) };
}

export function requireApiKey() {
  return requireModelSettings().apiKey;
}
