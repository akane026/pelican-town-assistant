// @vitest-environment jsdom
import { afterEach, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { ConnectionSettings } from './connection-settings';
import { CREDENTIAL_KEY, hasApiKey, requireApiKey, setApiKey } from '@/lib/credentials';

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  setApiKey('');
});

it('persists, replaces and removes a key without network calls', () => {
  const write = vi.spyOn(Storage.prototype, 'setItem');
  const fetcher = vi.spyOn(globalThis, 'fetch');
  const onSaved = vi.fn();
  render(<ConnectionSettings onSaved={onSaved} />);
  const input = screen.getByLabelText('API 密钥');
  expect(input).toHaveAttribute('type', 'password');
  for (const key of ['synthetic-first-key', 'synthetic-second-key']) {
    fireEvent.change(input, { target: { value: ` ${key} ` } });
    fireEvent.click(screen.getByRole('button', { name: '保存并返回' }));
    expect(requireApiKey()).toBe(key);
    expect(input).toHaveValue(key);
    expect(localStorage.getItem(CREDENTIAL_KEY)).toBe(key);
  }
  fireEvent.click(screen.getByRole('button', { name: '清除密钥' }));
  expect(hasApiKey()).toBe(false);
  expect(input).toHaveValue('');
  expect(onSaved).toHaveBeenCalledTimes(2);
  expect(write).toHaveBeenCalledTimes(2);
  expect(localStorage.getItem(CREDENTIAL_KEY)).toBeNull();
  expect(fetcher).not.toHaveBeenCalled();
});

it('prefills the saved key when reopening settings and masks it until requested', () => {
  setApiKey('synthetic-saved-key');
  const first = render(<ConnectionSettings onSaved={vi.fn()} />);
  const input = screen.getByLabelText('API 密钥');
  expect(input).toHaveValue('synthetic-saved-key');
  expect(input).toHaveAttribute('type', 'password');
  fireEvent.click(screen.getByRole('button', { name: '显示密钥' }));
  expect(input).toHaveAttribute('type', 'text');
  fireEvent.change(input, { target: { value: 'unsaved-draft' } });
  first.unmount();
  render(<ConnectionSettings onSaved={vi.fn()} />);
  expect(screen.getByLabelText('API 密钥')).toHaveValue('synthetic-saved-key');
  expect(screen.getByLabelText('API 密钥')).toHaveAttribute('type', 'password');
  expect(requireApiKey()).toBe('synthetic-saved-key');
});

it('reflects a replacement key from another tab without clearing the field', () => {
  setApiKey('synthetic-old-key');
  render(<ConnectionSettings onSaved={vi.fn()} />);
  localStorage.setItem(CREDENTIAL_KEY, 'synthetic-new-key');
  fireEvent(
    window,
    new StorageEvent('storage', { key: CREDENTIAL_KEY, storageArea: localStorage }),
  );
  expect(screen.getByLabelText('API 密钥')).toHaveValue('synthetic-new-key');
});

it('reports blocked storage without claiming to save or closing the dialog', () => {
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw new DOMException('Blocked', 'SecurityError');
  });
  const onSaved = vi.fn();
  render(<ConnectionSettings onSaved={onSaved} />);
  fireEvent.change(screen.getByLabelText('API 密钥'), {
    target: { value: 'synthetic-key' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存并返回' }));
  expect(screen.getByRole('alert')).toHaveTextContent('存储权限');
  expect(hasApiKey()).toBe(false);
  expect(onSaved).not.toHaveBeenCalled();
});

it('shows an error if clearing is blocked and keeps the saved status', () => {
  setApiKey('synthetic-key');
  vi.spyOn(Storage.prototype, 'removeItem').mockImplementation(() => {
    throw new DOMException('Blocked', 'SecurityError');
  });
  render(<ConnectionSettings onSaved={vi.fn()} />);
  fireEvent.click(screen.getByRole('button', { name: '清除密钥' }));
  expect(screen.getByRole('alert')).toHaveTextContent('存储权限');
  expect(requireApiKey()).toBe('synthetic-key');
});

it('updates settings when another tab clears the credential', () => {
  setApiKey('synthetic-key');
  render(<ConnectionSettings onSaved={vi.fn()} />);
  localStorage.removeItem(CREDENTIAL_KEY);
  fireEvent(
    window,
    new StorageEvent('storage', {
      key: CREDENTIAL_KEY,
      storageArea: localStorage,
      newValue: null,
    }),
  );
  expect(screen.queryByRole('button', { name: '清除密钥' })).not.toBeInTheDocument();
});

it('rejects malformed keys without discarding the previous key', () => {
  setApiKey('synthetic-good-key');
  render(<ConnectionSettings onSaved={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('API 密钥'), {
    target: { value: 'contains spaces' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存并返回' }));
  expect(screen.getByRole('alert')).toHaveTextContent('密钥格式不正确');
  expect(requireApiKey()).toBe('synthetic-good-key');
});

it('switches services without reusing the old key and reloads the custom configuration', () => {
  setApiKey('synthetic-campus-key');
  const screenBeforeSave = render(<ConnectionSettings onSaved={vi.fn()} />);
  fireEvent.change(screen.getByLabelText('API 服务'), { target: { value: 'custom' } });
  expect(screen.getByLabelText('API 密钥')).toHaveValue('');
  fireEvent.change(screen.getByLabelText('API 地址'), {
    target: { value: 'https://custom.example/v1/chat/completions' },
  });
  fireEvent.change(screen.getByLabelText('文本模型'), { target: { value: 'text-test' } });
  fireEvent.change(screen.getByLabelText('API 密钥'), {
    target: { value: 'synthetic-custom-key' },
  });
  fireEvent.click(screen.getByRole('button', { name: '保存并返回' }));
  screenBeforeSave.unmount();
  render(<ConnectionSettings onSaved={vi.fn()} />);
  expect(screen.getByLabelText('API 服务')).toHaveValue('custom');
  expect(screen.getByLabelText('API 地址')).toHaveValue('https://custom.example/v1');
  expect(screen.getByLabelText('文本模型')).toHaveValue('text-test');
  expect(screen.getByLabelText('API 密钥')).toHaveValue('synthetic-custom-key');
  fireEvent.change(screen.getByLabelText('API 地址'), {
    target: { value: 'https://other.example/v1' },
  });
  expect(screen.getByLabelText('API 密钥')).toHaveValue('');
});
