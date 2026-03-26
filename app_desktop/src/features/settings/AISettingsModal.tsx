import { useState } from 'react';
import { Input, Button, Tabs } from '../../components/ui';
import type { Tab } from '../../components/ui';
import './AISettingsModal.css';

export type AIModelRoles = {
  vision_facts: string;
  text_filter_translate: string;
  narrator: string;
  chapter_writer: string;
  embedding: string;
  crop_agent: string;
};

export type AISettings = {
  provider: string;
  provider_name: string;
  base_url: string;
  api_key: string;
  preset: 'fast' | 'balanced' | 'best_quality';
  auto_fallback: boolean;
  fallback_model: string;
  models: AIModelRoles;
};

export type AISettingsTestResult = {
  connection: {
    ok: boolean;
    message: string;
  };
  roles: {
    vision_facts: { ok: boolean; model?: string; message: string };
    text_filter_translate: { ok: boolean; model?: string; message: string };
    narrator: { ok: boolean; model?: string; message: string };
    chapter_writer: { ok: boolean; model?: string; message: string };
    embedding: { ok: boolean; model?: string; message: string };
    crop_agent: { ok: boolean; model?: string; message: string };
  };
  all_ok: boolean;
};

interface AISettingsModalProps {
  settings: AISettings;
  onClose: () => void;
  onSave: (settings: AISettings) => Promise<void>;
  onTest: (settings: AISettings) => Promise<AISettingsTestResult>;
  isSaving: boolean;
  isTesting: boolean;
  testResult: AISettingsTestResult | null;
}

export function AISettingsModal({
  settings: initialSettings,
  onClose,
  onSave,
  onTest,
  isSaving,
  isTesting,
  testResult,
}: AISettingsModalProps) {
  const [settings, setSettings] = useState<AISettings>(initialSettings);
  const [error, setError] = useState('');

  function updateField<K extends keyof AISettings>(field: K, value: AISettings[K]) {
    setSettings((prev) => ({ ...prev, [field]: value }));
  }

  function updateModelField<K extends keyof AIModelRoles>(field: K, value: string) {
    setSettings((prev) => ({
      ...prev,
      models: { ...prev.models, [field]: value },
    }));
  }

  async function handleSave() {
    try {
      setError('');
      await onSave(settings);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Lưu thất bại');
    }
  }

  async function handleTest() {
    try {
      setError('');
      await onTest(settings);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Test thất bại');
    }
  }

  const tabs: Tab[] = [
    {
      id: 'connection',
      label: 'Kết nối',
      content: (
        <div className="ai-settings-tab">
          <Input
            label="Provider Name"
            value={settings.provider_name}
            onChange={(e) => updateField('provider_name', e.target.value)}
            placeholder="OpenAI Compatible"
          />

          <Input
            label="Base URL"
            value={settings.base_url}
            onChange={(e) => updateField('base_url', e.target.value)}
            placeholder="https://api.openai.com/v1"
          />

          <Input
            label="API Key"
            type="password"
            value={settings.api_key}
            onChange={(e) => updateField('api_key', e.target.value)}
            placeholder="sk-..."
          />

          {testResult && (
            <div className={`test-result ${testResult.connection.ok ? 'success' : 'error'}`}>
              <strong>{testResult.connection.ok ? '✓' : '✗'} Kết nối:</strong>{' '}
              {testResult.connection.message}
            </div>
          )}
        </div>
      ),
    },
    {
      id: 'models',
      label: 'Models',
      content: (
        <div className="ai-settings-tab">
          <Input
            label="Vision Facts"
            value={settings.models.vision_facts}
            onChange={(e) => updateModelField('vision_facts', e.target.value)}
            placeholder="gpt-4o-mini"
            hint="Model cho vision analysis"
          />

          <Input
            label="Text Filter & Translate"
            value={settings.models.text_filter_translate}
            onChange={(e) => updateModelField('text_filter_translate', e.target.value)}
            placeholder="gpt-4o-mini"
            hint="Model cho text processing"
          />

          <Input
            label="Narrator"
            value={settings.models.narrator}
            onChange={(e) => updateModelField('narrator', e.target.value)}
            placeholder="gpt-4o"
            hint="Model cho narrator writing"
          />

          <Input
            label="Chapter Writer"
            value={settings.models.chapter_writer}
            onChange={(e) => updateModelField('chapter_writer', e.target.value)}
            placeholder="gpt-4o"
            hint="Model cho chapter summary"
          />

          <Input
            label="Embedding"
            value={settings.models.embedding}
            onChange={(e) => updateModelField('embedding', e.target.value)}
            placeholder="text-embedding-3-small"
            hint="Model cho embeddings"
          />

          <Input
            label="Crop Agent"
            value={settings.models.crop_agent}
            onChange={(e) => updateModelField('crop_agent', e.target.value)}
            placeholder="gpt-4o-mini"
            hint="Model cho crop suggestions"
          />

          {testResult && (
            <div className="test-results-grid">
              {Object.entries(testResult.roles).map(([role, result]) => (
                <div key={role} className={`test-result-item ${result.ok ? 'success' : 'error'}`}>
                  <span className="test-result-icon">{result.ok ? '✓' : '✗'}</span>
                  <div>
                    <strong>{role.replace(/_/g, ' ')}</strong>
                    <p>{result.message}</p>
                    {result.model && <small>Model: {result.model}</small>}
                  </div>
                </div>
              ))}
            </div>
          )}
        </div>
      ),
    },
    {
      id: 'advanced',
      label: 'Nâng cao',
      content: (
        <div className="ai-settings-tab">
          <div className="input-group">
            <label htmlFor="preset">Preset</label>
            <select
              id="preset"
              className="input"
              value={settings.preset}
              onChange={(e) => updateField('preset', e.target.value as AISettings['preset'])}
            >
              <option value="fast">Fast</option>
              <option value="balanced">Balanced</option>
              <option value="best_quality">Best Quality</option>
            </select>
            <span className="input-hint">
              Fast: Bỏ qua embeddings. Balanced: Cân bằng. Best: Chất lượng cao nhất.
            </span>
          </div>

          <div className="input-group">
            <label>
              <input
                type="checkbox"
                checked={settings.auto_fallback}
                onChange={(e) => updateField('auto_fallback', e.target.checked)}
              />
              <span style={{ marginLeft: '8px' }}>Auto Fallback</span>
            </label>
            <span className="input-hint">Tự động dùng fallback model khi lỗi</span>
          </div>

          <Input
            label="Fallback Model"
            value={settings.fallback_model}
            onChange={(e) => updateField('fallback_model', e.target.value)}
            placeholder="gpt-4o-mini"
            hint="Model dự phòng khi primary model lỗi"
            disabled={!settings.auto_fallback}
          />
        </div>
      ),
    },
  ];

  return (
    <div className="modal-overlay" role="presentation" onClick={onClose}>
      <div
        className="modal-content ai-settings-modal"
        onClick={(e) => e.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="ai-settings-title"
      >
        <div className="modal-header">
          <div>
            <p className="section-label">Cài đặt</p>
            <h2 id="ai-settings-title">AI Settings</h2>
          </div>
          <button
            type="button"
            className="close-btn"
            onClick={onClose}
            aria-label="Đóng"
            disabled={isSaving || isTesting}
          >
            ×
          </button>
        </div>

        <div className="modal-body">
          {error && <div className="error-banner">{error}</div>}
          <Tabs tabs={tabs} defaultTab="connection" />
        </div>

        <div className="modal-footer">
          <Button variant="ghost" onClick={onClose} disabled={isSaving || isTesting}>
            Hủy
          </Button>
          <Button
            variant="secondary"
            onClick={handleTest}
            loading={isTesting}
            disabled={isSaving}
          >
            Test Connection
          </Button>
          <Button variant="primary" onClick={handleSave} loading={isSaving} disabled={isTesting}>
            Lưu
          </Button>
        </div>
      </div>
    </div>
  );
}
