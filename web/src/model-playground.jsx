import { useEffect, useRef, useState } from 'react';
import { customerApi, requestErrorMessage } from './api.js';
import { KeyReveal } from './key-reveal.jsx';
import { httpsImageUrl, modelApi } from './model-api.js';
import { ExperienceFrame } from './model-experience.jsx';
import { formatDate } from './workbench-format.jsx';
import './model-playground.css';

const keyPattern = /^vap_live_[A-Za-z0-9_-]{43}$/;
const utcTimestamp = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/;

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

export function ModelPlayground({ csrfToken, onExpired, onKeysChanged }) {
  const [inputKey, setInputKey] = useState('');
  const [inputExpiresAt, setInputExpiresAt] = useState(null);
  const [activeKey, setActiveKey] = useState(null);
  const [createdKey, setCreatedKey] = useState(null);
  const [expiresInSeconds, setExpiresInSeconds] = useState(3600);
  const [models, setModels] = useState([]);
  const [mode, setMode] = useState('text');
  const [selectedModel, setSelectedModel] = useState('');
  const [prompt, setPrompt] = useState('');
  const [imageUrl, setImageUrl] = useState('');
  const [maxTokens, setMaxTokens] = useState('');
  const [result, setResult] = useState(null);
  const [resultView, setResultView] = useState('preview');
  const [pending, setPending] = useState(null);
  const [error, setError] = useState('');
  const operation = useRef(null);
  const retry = useRef(null);
  const advanced = useRef(null);

  const eligibleModels = models.filter(({ type }) => type === mode);
  const model = eligibleModels.find(({ id }) => id === selectedModel)?.id ?? eligibleModels[0]?.id ?? '';
  const imageMode = mode === 'image';
  const maxPromptLength = imageMode ? 8000 : 32768;

  useEffect(() => () => operation.current?.abort(), []);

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

  function connect(event) {
    event.preventDefault();
    const key = inputKey.trim();
    if (!keyPattern.test(key)) {
      setError('请填写工作台生成的业务 Key。');
      return;
    }
    void action('connect', (signal) => connectKey(key, inputExpiresAt, signal));
  }

  function createKey() {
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
      const { secret, key } = created ?? {};
      if (typeof secret !== 'string' || !keyPattern.test(secret)) throw new Error('Invalid created API Key');
      const expiresAt = key?.expiresAt;
      if (typeof expiresAt !== 'string' || !utcTimestamp.test(expiresAt) || !Number.isFinite(Date.parse(expiresAt))) {
        setError('暂时无法验证临时 Key 的有效期，请稍后重试。');
        return;
      }
      setInputKey(secret);
      setInputExpiresAt(expiresAt);
      setCreatedKey({ secret, expiresAt });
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
    const reference = imageMode && imageUrl.trim() ? httpsImageUrl(imageUrl.trim()) : null;
    if (imageMode && imageUrl.trim() && !reference) {
      setError('请输入公开的 HTTPS 参考图地址。');
      advanced.current.open = true;
      return;
    }
    action('generate', async (signal) => {
      setResult(null);
      setResultView('preview');
      if (imageMode) {
        const body = { model, prompt: prompt.trim(), ...(reference ? { image: reference } : {}) };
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
          ...(maxTokens ? { max_tokens: Number(maxTokens) } : {}),
        };
        const response = await modelApi.chat(activeKey.secret, body, signal);
        const content = response.choices?.[0]?.message?.content;
        if (typeof content !== 'string' || !content.trim()) throw new Error('No text content');
        setResult({ type: mode, content, response });
      }
    });
  }

  function resetKey() {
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
        <section className="panel" aria-labelledby="model-input-heading">
          <div className="panel-head"><h2 id="model-input-heading">输入</h2></div>
          <div className="model-panel-body">
            {activeKey ? (
              <div className="model-key-state">
                <div className="model-key-note">
                  <span>已连接项目 API Key</span>
                  {activeKey.expiresAt && <small>到期时间：{formatDate(activeKey.expiresAt)}（北京时间）</small>}
                </div>
                <button className="button secondary" type="button" onClick={resetKey} disabled={Boolean(pending)}>更换 Key</button>
              </div>
            ) : (
              <form className="model-form model-key-state" onSubmit={connect}>
                <label>
                  业务 API Key
                  <input required type="password" autoComplete="off" spellCheck={false} value={inputKey}
                    placeholder="vap_live_…" onChange={(event) => {
                      setInputKey(event.target.value);
                      setInputExpiresAt(null);
                    }} disabled={Boolean(pending)} />
                </label>
                <button className="button secondary" type="submit" disabled={Boolean(pending)}>
                  {pending === 'connect' ? '正在验证…' : '连接 API Key'}
                </button>
                <div className="model-key-actions">
                  <label>
                    临时 Key 有效期
                    <select value={expiresInSeconds} disabled={Boolean(pending || createdKey)}
                      onChange={(event) => setExpiresInSeconds(Number(event.target.value))}>
                      <option value={900}>15 分钟</option>
                      <option value={3600}>1 小时（默认）</option>
                      <option value={86400}>24 小时</option>
                    </select>
                  </label>
                  <button className="button secondary" type="button" onClick={createKey} disabled={Boolean(pending || createdKey)}>
                    {pending === 'create' ? '正在创建…' : '创建临时 Key'}
                  </button>
                </div>
              </form>
            )}
            {createdKey && <KeyReveal secret={createdKey.secret} expiresAt={createdKey.expiresAt} onClose={() => setCreatedKey(null)} />}
            <form className="model-form" onSubmit={generate}>
              <fieldset disabled={Boolean(pending)}>
                <label>
                  模型
                  <select value={model} onChange={(event) => setSelectedModel(event.target.value)} disabled={!model}>
                    {!model && <option value="">{activeKey ? '项目暂无可用模型' : '连接 API Key 后选择'}</option>}
                    {eligibleModels.map(({ id }) => <option key={id}>{id}</option>)}
                  </select>
                </label>
                {activeKey && !model && <p className="message" role="status">项目暂时没有这类可用模型。</p>}
                <label>
                  提示词
                  <textarea required rows={5} maxLength={maxPromptLength} value={prompt}
                    placeholder={imageMode ? '描述要生成的画面' : '输入要向模型提问的内容'}
                    onChange={(event) => setPrompt(event.target.value)} />
                </label>
                <details className="experience-advanced" key={mode} ref={advanced}
                  onInvalid={(event) => { event.currentTarget.open = true; }}>
                  <summary>高级参数{(imageMode ? imageUrl : maxTokens) ? '（已设置）' : ''}</summary>
                  {imageMode ? (
                    <label>
                      参考图地址（选填）
                      <input type="url" pattern="https://.+" value={imageUrl} onChange={(event) => setImageUrl(event.target.value)} placeholder="https://" />
                    </label>
                  ) : (
                    <label>
                      输出 Token 上限（选填）
                      <input type="number" min={1} max={65536} value={maxTokens}
                        placeholder="模型默认值" onChange={(event) => setMaxTokens(event.target.value)} />
                    </label>
                  )}
                </details>
                <button className="button primary" type="submit" disabled={!model || !prompt.trim()}>
                  {pending === 'generate' ? '正在生成…' : imageMode ? '生成图片' : '生成文本'}
                </button>
              </fieldset>
            </form>
            {error && <p className="message error" role="alert">{error}</p>}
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
