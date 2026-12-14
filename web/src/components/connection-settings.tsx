import { useState } from 'react';
import { Eye, EyeOff } from 'lucide-react';
import {
  modelServices,
  newModelSettings,
  saveModelSettings,
  useModelSettings,
  type ModelService,
  type ModelSettings,
} from '@/lib/credentials';
import { errorMessage } from '@/lib/api';
import { Button } from './ui/button';

export function ConnectionSettings({ onSaved }: { onSaved: () => void }) {
  const saved = useModelSettings();
  const [draft, setDraft] = useState<ModelSettings | null>(null);
  const [visible, setVisible] = useState(false);
  const [error, setError] = useState('');
  const settings = draft ?? saved;
  const { provider, baseUrl, model, visionModel, apiKey } = settings;
  const isDefault = provider === 'chatecnu';
  const canClear = Boolean(
    saved.apiKey && provider === saved.provider && baseUrl === saved.baseUrl,
  );

  function update(changes: Partial<ModelSettings>) {
    setDraft({ ...settings, ...changes });
    setError('');
  }

  function save(next: ModelSettings, close: boolean) {
    try {
      saveModelSettings(next);
      setDraft(null);
      setVisible(false);
      setError('');
      if (close) onSaved();
    } catch (reason) {
      setError(errorMessage(reason));
    }
  }

  return (
    <section aria-labelledby="connection-heading" className="connection-settings">
      <h3 id="connection-heading">模型连接</h3>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          save(settings, true);
        }}
      >
        <label htmlFor="model-provider">API 服务</label>
        <select
          id="model-provider"
          value={provider}
          onChange={(event) => {
            const next = event.target.value as ModelService;
            setDraft(next === saved.provider ? saved : newModelSettings(next));
            setVisible(false);
            setError('');
          }}
        >
          {Object.entries(modelServices).map(([value, service]) => (
            <option key={value} value={value}>
              {service.label}
            </option>
          ))}
        </select>
        {provider === 'custom' && (
          <>
            <label htmlFor="model-base-url">API 地址</label>
            <input
              id="model-base-url"
              type="url"
              required
              maxLength={2048}
              value={baseUrl}
              placeholder="https://api.example.com/v1"
              autoCapitalize="none"
              spellCheck={false}
              onChange={(event) => {
                update({ baseUrl: event.target.value, apiKey: '' });
                setVisible(false);
              }}
            />
          </>
        )}
        <div className="form-grid">
          <label>
            文本模型
            <input
              value={model}
              onChange={(event) => update({ model: event.target.value })}
              required={!isDefault}
              maxLength={200}
              autoCapitalize="none"
              spellCheck={false}
              placeholder={isDefault ? '使用服务端默认模型' : '填写模型名称'}
            />
          </label>
          <label>
            视觉模型（可选）
            <input
              value={visionModel}
              onChange={(event) => update({ visionModel: event.target.value })}
              maxLength={200}
              autoCapitalize="none"
              spellCheck={false}
              placeholder={isDefault && !model ? '使用服务端默认模型' : '与文本模型相同'}
            />
          </label>
        </div>
        <label htmlFor="model-api-key">API 密钥</label>
        <div className="credential-input">
          <input
            id="model-api-key"
            type={visible ? 'text' : 'password'}
            value={apiKey}
            onChange={(event) => update({ apiKey: event.target.value })}
            placeholder="输入对应服务的 API 密钥"
            autoComplete="off"
            autoCapitalize="none"
            spellCheck={false}
            maxLength={512}
            required
          />
          <button
            type="button"
            className="icon-button credential-visibility"
            aria-label={visible ? '隐藏密钥' : '显示密钥'}
            aria-pressed={visible}
            onClick={() => setVisible(!visible)}
          >
            {visible ? <EyeOff size={19} /> : <Eye size={19} />}
          </button>
        </div>
        {error && <p role="alert">{error}</p>}
        <div className="button-row">
          <Button className="town-button" disabled={!apiKey.trim()}>
            保存并返回
          </Button>
          {canClear && (
            <Button
              type="button"
              className="town-button secondary"
              onClick={() => save({ ...saved, apiKey: '' }, false)}
            >
              清除密钥
            </Button>
          )}
        </div>
      </form>
    </section>
  );
}
