import { useEffect, useRef, useState } from 'react';
import { customerApi, requestErrorMessage } from './api.js';
import { businessKeyPattern, ExperienceKeyOptions, readTemporaryExperienceKey } from './experience-key.jsx';
import { KeyReveal } from './key-reveal.jsx';
import { httpsImageUrl, modelApi } from './model-api.js';
import { ExperienceFrame } from './model-experience.jsx';
import { formatDate } from './workbench-format.jsx';
import './model-playground.css';

function displayError(error) {
  if (error.status === 401 || error.status === 403) return '业务 Key 无效、已撤销或已过期。请连接本项目的有效 Key。';
  if (error.status === 409) return '图片请求尚待确认。请稍后用相同参数重试。';
  if (error.code === 'key_concurrency_exceeded') return '当前业务 Key 已达到共享并发上限，请等已有生成结束后重试。';
  if (error.status === 503) return '当前模型暂时不可用。';
  return requestErrorMessage(error);
}

function Answer({ output, busy, view, imageMode }) {
  if (busy) return <p className="empty" role="status">正在生成结果…</p>;
  if (!output) return <p className="empty">{imageMode ? '生成的图片会显示在这里。' : '模型的回复会显示在这里。'}</p>;
  if (view === 'json') {
    return <pre className="experience-result-json" tabIndex={0}><code>{JSON.stringify(output.response, null, 2)}</code></pre>;
  }
  if (output.type === 'text') return <p className="model-answer" aria-live="polite">{output.content}</p>;
  return output.urls.map((url, index) => (
    <figure className="model-image" key={index}>
      <img src={url} alt={'生成图片 ' + (index + 1)} referrerPolicy="no-referrer" />
      <figcaption><a href={url} target="_blank" rel="noopener noreferrer">打开原图</a></figcaption>
    </figure>
  ));
}

function TextSettings({ settings, onChange }) {
  return (
    <div className="model-advanced-fields">
      <label>
        输出 Token 上限
        <input type="number" min={1} max={65536} value={settings.maxTokens}
          placeholder="模型默认值" onChange={(event) => onChange('maxTokens', event.target.value)} />
      </label>
      <label>
        温度（Temperature）
        <input type="number" min={0} max={2} step="any" value={settings.temperature}
          placeholder="模型默认值" onChange={(event) => onChange('temperature', event.target.value)} />
      </label>
      <label>
        采样概率（Top P）
        <input type="number" min={0} max={1} step="any" value={settings.topP}
          placeholder="模型默认值" onChange={(event) => onChange('topP', event.target.value)} />
      </label>
      <div className="model-advanced-field">
        <label htmlFor="model-thinking">思考模式</label>
        <select id="model-thinking" value={settings.thinking} onChange={(event) => onChange('thinking', event.target.value)}>
          <option value="">模型默认</option>
          <option value="enabled">开启</option>
          <option value="disabled">关闭</option>
        </select>
      </div>
    </div>
  );
}

function ImageSettings({ settings, onChange }) {
  return (
    <div className="model-advanced-fields">
      <label className="model-reference-url">
        参考图地址（选填）
        <input type="url" pattern="https://.+" value={settings.imageUrl}
          onChange={(event) => onChange('imageUrl', event.target.value)} placeholder="https://" />
      </label>
      <div className="model-advanced-field">
        <label htmlFor="model-image-size">图片尺寸</label>
        <select id="model-image-size" value={settings.size} onChange={(event) => onChange('size', event.target.value)}>
          <option value="">模型默认</option>
          <option value="1K">1K</option>
          <option value="1.5K">1.5K</option>
          <option value="2K">2K</option>
        </select>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-image-format">输出格式</label>
        <select id="model-image-format" value={settings.outputFormat} onChange={(event) => onChange('outputFormat', event.target.value)}>
          <option value="">模型默认</option>
          <option value="png">PNG</option>
          <option value="jpeg">JPEG</option>
        </select>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-watermark">水印</label>
        <select id="model-watermark" value={settings.watermark} onChange={(event) => onChange('watermark', event.target.value)}>
          <option value="">模型默认</option>
          <option value="true">添加</option>
          <option value="false">关闭</option>
        </select>
      </div>
    </div>
  );
}

export function ModelPlayground({ csrfToken, onExpired, onKeysChanged }) {
  const [inputKey, setInputKey] = useState('');
  const [inputExpiresAt, setInputExpiresAt] = useState(null);
  const [activeKey, setActiveKey] = useState(null);
  const [createdKey, setCreatedKey] = useState(null);
  const [models, setModels] = useState([]);
  const [mode, setMode] = useState('text');
  const [selectedModel, setSelectedModel] = useState('');
  const [prompt, setPrompt] = useState('');
  const [textSettings, setTextSettings] = useState({ maxTokens: '', temperature: '', topP: '', thinking: '' });
  const [imageSettings, setImageSettings] = useState({ imageUrl: '', size: '', outputFormat: '', watermark: '' });
  const [result, setResult] = useState(null);
  const [resultView, setResultView] = useState('preview');
  const [pending, setPending] = useState(null);
  const [error, setError] = useState('');
  const keyInput = useRef(null);
  const restoreKeyFocus = useRef(false);
  const operation = useRef(null);
  const retry = useRef(null);
  const advanced = useRef(null);

  const imageMode = mode === 'image';
  const textModels = models.filter(({ type }) => type === 'text');
  const imageModels = models.filter(({ type }) => type === 'image');
  const eligibleModels = imageMode ? imageModels : textModels;
  const model = eligibleModels.find(({ id }) => id === selectedModel)?.id ?? eligibleModels[0]?.id ?? '';
  const maxPromptLength = imageMode ? 8000 : 32768;
  const hasAdvancedSettings = Object.values(imageMode ? imageSettings : textSettings).some(Boolean);

  useEffect(() => () => operation.current?.abort(), []);
  useEffect(() => {
    if (!activeKey && restoreKeyFocus.current) {
      restoreKeyFocus.current = false;
      keyInput.current?.focus();
    }
  }, [activeKey]);

  async function action(kind, callback) {
    if (operation.current) return;
    const controller = new AbortController();
    operation.current = controller;
    setError('');
    setPending(kind);
    try {
      await callback(controller.signal);
    } catch (error) {
      if (!controller.signal.aborted) {
        if (kind === 'generate' && error.status === 401) resetKey();
        setError(displayError(error));
      }
    } finally {
      operation.current = null;
      if (!controller.signal.aborted) setPending(null);
    }
  }

  async function connectKey(secret, expiresAt, signal) {
    try {
      await customerApi.verifyPlaygroundKey(secret, signal);
    } catch (error) {
      if (error.status === 401 && !signal.aborted) onExpired(true);
      throw error;
    }
    const response = await modelApi.list(secret, signal);
    signal.throwIfAborted();
    const publicModels = response.data.filter((item) => item && typeof item.id === 'string' && ['text', 'image'].includes(item.type));
    setModels(publicModels);
    setActiveKey({ secret, expiresAt });
    setInputKey('');
    setInputExpiresAt(null);
  }

  function connect() {
    const key = inputKey.trim();
    if (!businessKeyPattern.test(key)) {
      setError('请填写工作台生成的业务 Key。');
      keyInput.current?.focus();
      return;
    }
    void action('connect', (signal) => connectKey(key, inputExpiresAt, signal));
  }

  function createKey(expiresInSeconds) {
    void action('create', async (signal) => {
      let created;
      try {
        created = await customerApi.createTemporaryKey('模型体验', expiresInSeconds, csrfToken, signal);
      } catch (error) {
        if (error.status === 401 && !signal.aborted) onExpired(true);
        throw error;
      }
      onKeysChanged();
      signal.throwIfAborted();
      const key = readTemporaryExperienceKey(created);
      if (!key) {
        setError('暂时无法验证临时 Key 的有效期，请稍后重试。');
        return;
      }
      const { secret, expiresAt } = key;
      setInputKey(secret);
      setInputExpiresAt(expiresAt);
      setCreatedKey(key);
      await connectKey(secret, expiresAt, signal);
    });
  }

  function generate(event) {
    event.preventDefault();
    if (!activeKey || !model || !prompt.trim()) return;
    if (prompt.length > maxPromptLength) {
      setError('请将提示词缩短到 ' + maxPromptLength + ' 个字符以内。');
      return;
    }
    const { maxTokens, temperature, topP, thinking } = textSettings;
    const { imageUrl, size, outputFormat, watermark } = imageSettings;
    const reference = imageMode && imageUrl.trim() ? httpsImageUrl(imageUrl.trim()) : null;
    if (imageMode && imageUrl.trim() && !reference) {
      setError('请输入公开的 HTTPS 参考图地址。');
      advanced.current.open = true;
      return;
    }
    if (!imageMode && topP !== '' && Number(topP) <= 0) {
      setError('采样概率（Top P）需大于 0，且不超过 1。');
      advanced.current.open = true;
      return;
    }
    action('generate', async (signal) => {
      setResult(null);
      setResultView('preview');
      if (imageMode) {
        const body = {
          model,
          prompt: prompt.trim(),
          ...(reference ? { image: reference } : {}),
          ...(size ? { size } : {}),
          ...(outputFormat ? { output_format: outputFormat } : {}),
          ...(watermark !== '' ? { watermark: watermark === 'true' } : {}),
        };
        const fingerprint = JSON.stringify(body);
        if (retry.current?.fingerprint !== fingerprint) retry.current = { fingerprint, id: crypto.randomUUID() };
        const response = await modelApi.image(activeKey.secret, body, retry.current.id, signal);
        const images = response.data.flatMap((item) => {
          const url = httpsImageUrl(item?.url);
          return url ? [{ ...item, url }] : [];
        });
        if (!images.length) throw new Error('No image URLs');
        retry.current = null;
        setResult({ type: mode, urls: images.map(({ url }) => url), response: { ...response, data: images } });
      } else {
        const body = {
          model,
          messages: [{ role: 'user', content: prompt.trim() }],
          ...(maxTokens !== '' ? { max_tokens: Number(maxTokens) } : {}),
          ...(temperature !== '' ? { temperature: Number(temperature) } : {}),
          ...(topP !== '' ? { top_p: Number(topP) } : {}),
          ...(thinking ? { thinking: { type: thinking } } : {}),
        };
        const response = await modelApi.chat(activeKey.secret, body, signal);
        const content = response.choices?.[0]?.message?.content;
        if (typeof content !== 'string' || !content.trim()) throw new Error('No text content');
        setResult({ type: mode, content, response });
      }
    });
  }

  function resetKey() {
    restoreKeyFocus.current = true;
    setActiveKey(null);
    setInputKey('');
    setInputExpiresAt(null);
    setCreatedKey(null);
    setModels([]);
    setResult(null);
    setError('');
    retry.current = null;
  }

  return (
    <ExperienceFrame mode={mode} model={model} onApplyExample={setPrompt} examplesDisabled={Boolean(pending)} controls={(
      <label className="experience-kind">
        体验类型
        <select value={mode} disabled={Boolean(pending)} onChange={(event) => {
          setMode(event.target.value);
          setResult(null);
          setError('');
        }}>
          <option value="text">文本对话</option>
          <option value="image">图片生成</option>
        </select>
      </label>
    )}>
      <div className="model-playground">
        {!activeKey && (
          <ExperienceKeyOptions draft={inputKey} inputRef={keyInput} activity={pending} createDisabled={Boolean(createdKey)}
            onDraftChange={(draft) => {
              setInputKey(draft);
              setInputExpiresAt(null);
            }}
            onConnect={connect} onCreate={createKey} />
        )}
        {!activeKey && error && <p className="message error model-key-error" role="alert">{error}</p>}
        <section className="panel" aria-labelledby="model-input-heading">
          <div className="panel-head"><h2 id="model-input-heading">输入</h2></div>
          <div className="model-panel-body">
            {activeKey && (
              <div className="model-key-state">
                <div className="model-key-note">
                  <span>已连接项目 API Key</span>
                  {activeKey.expiresAt && <small>到期时间：{formatDate(activeKey.expiresAt)}（北京时间）</small>}
                </div>
                <button className="button secondary" type="button" onClick={resetKey} disabled={Boolean(pending)}>更换 Key</button>
              </div>
            )}
            {createdKey && <KeyReveal secret={createdKey.secret} expiresAt={createdKey.expiresAt} onClose={() => setCreatedKey(null)} />}
            <form className="model-form" onSubmit={generate}>
              <fieldset disabled={Boolean(pending)}>
                <label>
                  模型
                  <select value={model} onChange={(event) => setSelectedModel(event.target.value)} disabled={!model}
                    aria-describedby={activeKey ? 'model-catalog-counts' : undefined}>
                    {!model && <option value="">{activeKey ? '项目暂无可用模型' : '连接 API Key 后选择'}</option>}
                    {eligibleModels.map(({ id }) => <option key={id}>{id}</option>)}
                  </select>
                </label>
                {activeKey && <p className="model-catalog-note" id="model-catalog-counts">
                  可用模型：文本 {textModels.length} 个 · 图片 {imageModels.length} 个
                </p>}
                {activeKey && !model && <p className="message" role="status">项目暂时没有这类可用模型。</p>}
                <label>
                  提示词
                  <textarea required rows={5} maxLength={maxPromptLength} value={prompt}
                    placeholder={imageMode ? '描述要生成的画面' : '输入要向模型提问的内容'}
                    onChange={(event) => setPrompt(event.target.value)} />
                </label>
                <details className="experience-advanced" key={mode} ref={advanced}
                  onInvalid={(event) => { event.currentTarget.open = true; }}>
                  <summary>高级参数{hasAdvancedSettings ? '（已设置）' : ''}</summary>
                  {imageMode
                    ? <ImageSettings settings={imageSettings}
                      onChange={(name, value) => setImageSettings((settings) => ({ ...settings, [name]: value }))} />
                    : <TextSettings settings={textSettings}
                      onChange={(name, value) => setTextSettings((settings) => ({ ...settings, [name]: value }))} />}
                </details>
                <button className="button primary" type="submit" disabled={!model || !prompt.trim()}>
                  {pending === 'generate' ? '正在生成…' : imageMode ? '生成图片' : '生成文本'}
                </button>
              </fieldset>
            </form>
            {activeKey && error && <p className="message error" role="alert">{error}</p>}
          </div>
        </section>
        <section className="panel model-result" aria-labelledby="model-answer-heading">
          <div className="panel-head">
            <h2 id="model-answer-heading">结果</h2>
            {result && (
              <div className="experience-result-actions" role="group" aria-label="结果视图">
                <button type="button" aria-pressed={resultView === 'preview'} onClick={() => setResultView('preview')}>预览</button>
                <button type="button" aria-pressed={resultView === 'json'} onClick={() => setResultView('json')}>JSON</button>
              </div>
            )}
          </div>
          <div className="model-panel-body"><Answer output={result} busy={pending === 'generate'} view={resultView} imageMode={imageMode} /></div>
        </section>
      </div>
    </ExperienceFrame>
  );
}
