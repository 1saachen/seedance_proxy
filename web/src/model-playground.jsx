import { useEffect, useRef, useState } from 'react';
import { customerApi, projectSpendErrorMessage, requestErrorMessage } from './api.js';
import { businessKeyPattern, ExperienceKeyOptions, readTemporaryExperienceKey } from './experience-key.jsx';
import { KeyReveal } from './key-reveal.jsx';
import { httpsImageUrl, modelApi } from './model-api.js';
import { currentModelCommand, GLM_54, modelRequestDraft, MODEL_EXPERIENCE_PREVIEW_MODELS } from './model-experience-content.js';
import { CopyCurrentRequest, ExperienceFrame } from './model-experience.jsx';
import { CallCharge, PriceEstimate } from './experience-pricing.jsx';
import { imageSizeLimits } from './model-image-size.js';
import { formatDate, formatNumber } from './workbench-format.jsx';
import './model-playground.css';

const modelTypes = { text: '文本', image: '图片' };

function displayError(error) {
  const spendMessage = projectSpendErrorMessage(error.code);
  if (spendMessage) return spendMessage;
  if (error.code === 'key_ip_forbidden') return '当前来源 IP 不在白名单内，可在「API 接入」的 Key 设置中检查。';
  if (error.code === 'key_model_forbidden') return '此 Key 未获准调用该模型，请在「API 接入」查看可用模型。';
  if (error.status === 401 || error.status === 403) return '无法使用这个 API Key。请在「API 接入」确认 Key 仍然有效。';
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

function TextSettings({ model, settings, onChange }) {
  const thinkingRequired = model === GLM_54;
  return (
    <div className="model-advanced-fields">
      <div className="model-advanced-field">
        <label htmlFor="model-max-tokens">回答 Token 上限</label>
        <input id="model-max-tokens" type="number" min={1} max={65536} value={settings.maxTokens}
          aria-describedby="model-max-tokens-hint" placeholder="模型默认值"
          onChange={(event) => onChange('maxTokens', event.target.value)} />
        <small id="model-max-tokens-hint" className="model-field-hint">Rich 支持 1–65,536 的整数，默认 4,096。只限制回答长度，思考内容另计。</small>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-temperature">温度（Temperature）</label>
        <input id="model-temperature" type="number" min={0} max={2} step="any" value={settings.temperature}
          aria-describedby="model-temperature-hint" placeholder="模型默认值"
          onChange={(event) => onChange('temperature', event.target.value)} />
        <small id="model-temperature-hint" className="model-field-hint">0–2，例如 0.7。值越高，输出越多样。</small>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-top-p">采样概率（Top P）</label>
        <input id="model-top-p" type="number" min={0} max={1} step="any" value={settings.topP}
          aria-describedby="model-top-p-hint" placeholder="模型默认值"
          onChange={(event) => onChange('topP', event.target.value)} />
        <small id="model-top-p-hint" className="model-field-hint">0–1，例如 0.9。值越高，输出通常更多样。</small>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-thinking">思考模式</label>
        <select id="model-thinking" disabled={thinkingRequired} value={thinkingRequired ? 'enabled' : settings.thinking}
          onChange={(event) => onChange('thinking', event.target.value)}>
          <option value="">模型默认</option>
          <option value="enabled">{thinkingRequired ? '始终开启' : '开启'}</option>
          <option value="disabled">关闭</option>
        </select>
      </div>
    </div>
  );
}

function ImageSettings({ model, settings, onChange }) {
  const limits = imageSizeLimits(model);
  const defaultFormat = {
    'doubao-seedream-5.5': 'PNG',
    'doubao-seedream-5.0-pro': 'JPEG',
  }[model];

  return (
    <div className="model-advanced-fields">
      <div className="model-advanced-field model-reference-url">
        <label htmlFor="model-reference-image">参考图地址（选填）</label>
        <input id="model-reference-image" type="url" pattern="https://.+" maxLength={4096} value={settings.imageUrl}
          aria-describedby="model-reference-image-hint" onChange={(event) => onChange('imageUrl', event.target.value)}
          placeholder="https://example.com/reference.png" />
        <small id="model-reference-image-hint" className="model-field-hint">填一个公开可访问的 HTTPS 图片直链，最多 4096 个字符。</small>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-image-size">图片尺寸</label>
        <select id="model-image-size" value={settings.size} onChange={(event) => onChange('size', event.target.value)}>
          <option value="">{limits ? '模型默认（2K）' : '模型默认'}</option>
          <option value="1K">1K</option>
          <option value="1.5K">1.5K</option>
          <option value="2K">2K</option>
          <option value="custom">自定义（宽x高）</option>
        </select>
      </div>
      {settings.size === 'custom' && (
        <div className="model-advanced-field">
          <label htmlFor="model-custom-size">自定义尺寸</label>
          <input id="model-custom-size" type="text" required maxLength={13} value={settings.customSize}
            aria-describedby="model-custom-size-hint" placeholder="1024x1024"
            onChange={(event) => onChange('customSize', event.target.value)} />
          <small id="model-custom-size-hint" className="model-field-hint">
            宽x高，用小写 x 连接两个正整数，例如 1024x1024。
            {limits && <>总像素数 {formatNumber(limits.minPixels)}–{formatNumber(limits.maxPixels)}，长边与短边之比最高 {limits.maxAspectRatio}:1。</>}
          </small>
        </div>
      )}
      <div className="model-advanced-field">
        <label htmlFor="model-image-format">输出格式</label>
        <select id="model-image-format" value={settings.outputFormat} onChange={(event) => onChange('outputFormat', event.target.value)}>
          <option value="">{defaultFormat ? '模型默认（' + defaultFormat + '）' : '模型默认'}</option>
          <option value="png">PNG</option>
          <option value="jpeg">JPEG</option>
        </select>
      </div>
      <div className="model-advanced-field">
        <label htmlFor="model-watermark">水印</label>
        <select id="model-watermark" value={settings.watermark} onChange={(event) => onChange('watermark', event.target.value)}>
          <option value="">{limits ? '模型默认（添加）' : '模型默认'}</option>
          <option value="true">添加</option>
          <option value="false">关闭</option>
        </select>
      </div>
    </div>
  );
}

export function ModelPlayground({ csrfToken, onExpired, onKeysChanged, initialKind = 'text' }) {
  const [inputKey, setInputKey] = useState('');
  const [inputExpiresAt, setInputExpiresAt] = useState(null);
  const [activeKey, setActiveKey] = useState(null);
  const [createdKey, setCreatedKey] = useState(null);
  const [models, setModels] = useState([]);
  const [selectedModel, setSelectedModel] = useState(() => MODEL_EXPERIENCE_PREVIEW_MODELS.find(({ type }) => type === initialKind)?.id ?? '');
  const lastRouteKind = useRef(initialKind);
  const [prompts, setPrompts] = useState({ text: '', image: '' });
  const [textSettings, setTextSettings] = useState({ maxTokens: '', temperature: '', topP: '', thinking: '' });
  const [imageSettings, setImageSettings] = useState({ imageUrl: '', size: '', customSize: '', outputFormat: '', watermark: '' });
  const [result, setResult] = useState(null);
  const [resultView, setResultView] = useState('preview');
  const [pending, setPending] = useState(null);
  const [error, setError] = useState('');
  const keyInput = useRef(null);
  const restoreKeyFocus = useRef(false);
  const operation = useRef(null);
  const retry = useRef(null);
  const advanced = useRef(null);

  const catalog = activeKey ? models : MODEL_EXPERIENCE_PREVIEW_MODELS;
  const preferredKind = MODEL_EXPERIENCE_PREVIEW_MODELS.find(({ id }) => id === selectedModel)?.type ?? initialKind;
  const choice = catalog.find(({ id }) => id === selectedModel) ?? catalog.find(({ type }) => type === preferredKind) ?? catalog[0];
  const model = choice?.id ?? '';
  const mode = choice?.type ?? 'text';
  const imageMode = mode === 'image';
  const prompt = prompts[mode];
  const textModels = catalog.filter(({ type }) => type === 'text');
  const imageModels = catalog.filter(({ type }) => type === 'image');
  const maxPromptLength = imageMode ? 8000 : 32768;
  const { imageUrl, size, outputFormat, watermark } = imageSettings;
  const hasAdvancedSettings = (imageMode ? [imageUrl, size, outputFormat, watermark] : Object.values(textSettings)).some(Boolean);
  const draft = modelRequestDraft(mode, { model, prompt, textSettings, imageSettings });
  const body = draft.body;
  const request = prompt.trim() ? currentModelCommand(mode, body) : null;
  let estimate = null;
  let assumption;
  if (body && imageMode) {
    estimate = { modality: mode, model, inputImages: body.image ? 1 : 0, size: body.size };
  } else if (body) {
    // Approximate ordinary ASCII at four characters per token and other code points at one.
    const promptText = prompt.trim();
    const inputTokens = promptText
      ? Math.ceil(Array.from(promptText).reduce((sum, char) => sum + (char.codePointAt(0) < 128 ? 0.25 : 1), 0))
      : 1000;
    const outputTokens = body.max_tokens ?? 512;
    estimate = { modality: mode, model, inputTokens, outputTokens };
    assumption = promptText
      ? '输入量按提示词长度粗估，输出量用于试算。'
      : '此处展示用量示例。填写提示词后按当前输入估算。';
  }

  useEffect(() => () => operation.current?.abort(), []);
  useEffect(() => {
    if (lastRouteKind.current === initialKind || pending) return;
    lastRouteKind.current = initialKind;
    const target = catalog.find(({ type }) => type === initialKind);
    if (target && mode !== initialKind) selectModel(target.id);
  }, [initialKind, catalog, mode, pending]);
  useEffect(() => {
    if (!activeKey && restoreKeyFocus.current) {
      restoreKeyFocus.current = false;
      keyInput.current?.focus();
    }
  }, [activeKey]);

  function changePrompt(value) {
    setPrompts((previous) => ({ ...previous, [mode]: value }));
  }

  function selectModel(id) {
    setSelectedModel(id);
    setResult(null);
    setError('');
  }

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
    if (!body) {
      setError(draft.problem);
      advanced.current.open = true;
      return;
    }
    action('generate', async (signal) => {
      setResult(null);
      setResultView('preview');
      if (imageMode) {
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
    <ExperienceFrame mode={mode} model={model} request={request} onApplyExample={changePrompt} examplesDisabled={Boolean(pending)}>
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
                <div className="model-advanced-field model-picker">
                  <div className="model-picker-label">
                    <label htmlFor="experience-model">模型</label>
                    {model && <span className="model-kind-badge">{modelTypes[mode]}生成</span>}
                  </div>
                  <select id="experience-model" value={model} disabled={!model} aria-describedby="model-catalog-counts"
                    onChange={(event) => selectModel(event.target.value)}>
                    {!model && <option value="">项目暂无可用模型</option>}
                    {[textModels, imageModels].map((group) => {
                      if (!group.length) return null;
                      const label = modelTypes[group[0].type];
                      return (
                        <optgroup key={group[0].type} label={label + '模型'}>
                          {group.map(({ id }) => <option key={id} value={id}>{id} · {label}</option>)}
                        </optgroup>
                      );
                    })}
                  </select>
                </div>
                <p className="model-catalog-note" id="model-catalog-counts">
                  {activeKey ? '可用模型：文本 ' + textModels.length + ' 个 · 图片 ' + imageModels.length + ' 个'
                    : '可先选模型预览参数，连接 Key 后确认可用模型。'}
                </p>
                <label>
                  提示词
                  <textarea required rows={5} maxLength={maxPromptLength} value={prompt}
                    placeholder={imageMode ? '描述要生成的画面' : '输入要向模型提问的内容'}
                    onChange={(event) => changePrompt(event.target.value)} />
                </label>
                <details className="experience-advanced" ref={advanced}
                  onInvalid={(event) => { event.currentTarget.open = true; }}>
                  <summary>高级参数{hasAdvancedSettings ? '（已设置）' : ''}</summary>
                  {imageMode
                    ? <ImageSettings model={model} settings={imageSettings}
                      onChange={(name, value) => setImageSettings((settings) => ({ ...settings, [name]: value }))} />
                    : <TextSettings model={model} settings={textSettings}
                      onChange={(name, value) => setTextSettings((settings) => ({ ...settings, [name]: value }))} />}
                </details>
                <PriceEstimate inputs={estimate} csrfToken={csrfToken} assumption={assumption} emptyMessage={draft.problem || '填写提示词后可预估费用。'} />
                <div className="experience-submit-actions">
                  <button className="button primary" type="submit" disabled={!activeKey || !model || !prompt.trim()}>
                    {pending === 'generate' ? '正在生成…' : imageMode ? '生成图片' : '生成文本'}
                  </button>
                  <CopyCurrentRequest request={request} />
                </div>
                {request?.note && <p className="model-field-hint">{request.note}</p>}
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
          <div className="model-panel-body">
            <Answer output={result} busy={pending === 'generate'} view={resultView} imageMode={imageMode} />
            {result && <CallCharge id={result.response.id} />}
          </div>
        </section>
      </div>
    </ExperienceFrame>
  );
}
