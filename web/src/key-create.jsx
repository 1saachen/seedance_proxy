import { useEffect, useRef, useState } from 'react';
import { customerApi, requestErrorMessage } from './api.js';
import { beijingMinute, keyCreateBody, keyLifetimes } from './key-options.js';
import './key-create.css';

const modelGroups = [['text', '文本对话'], ['image', '图片生成'], ['video', '视频生成']];

export function KeyModelScope({ models }) {
  if (models == null) return '项目全部模型';
  if (!models.length) return '暂无已授权模型';
  if (models.length === 1) return <code>{models[0]}</code>;
  return (
    <details className="key-scope-details">
      <summary>{models.length} 个指定模型</summary>
      <ul>{models.map((id) => <li key={id}><code>{id}</code></li>)}</ul>
    </details>
  );
}

export function KeyCreateDialog({ csrfToken, onExpired, onCreated, onClose }) {
  const dialog = useRef(null);
  const submitting = useRef(false);
  const [name, setName] = useState('');
  const [lifetime, setLifetime] = useState('permanent');
  const [customExpiry, setCustomExpiry] = useState('');
  const [scope, setScope] = useState('all');
  const [selected, setSelected] = useState([]);
  const [models, setModels] = useState(null);
  const [revision, reload] = useState(0);
  const [catalogError, setCatalogError] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const node = dialog.current;
    node.showModal();
    return () => node.close();
  }, []);

  useEffect(() => {
    if (scope !== 'selected') return;
    const controller = new AbortController();
    setModels(null);
    setCatalogError('');
    customerApi.keyModels(controller.signal).then(({ models: available }) => {
      if (controller.signal.aborted) return;
      setModels(available);
      setSelected((ids) => ids.filter((id) => available.some((m) => m.id === id)));
    }).catch((problem) => {
      if (controller.signal.aborted) return;
      if (problem.status === 401) onExpired(true);
      else setCatalogError('未能加载项目模型。');
    });
    return () => controller.abort();
  }, [scope, revision, onExpired]);

  function cancel() {
    if (submitting.current) return;
    dialog.current.close();
    onClose();
  }

  async function create(event) {
    event.preventDefault();
    if (submitting.current) return;
    let body;
    try {
      body = keyCreateBody({ name, lifetime, customExpiry, scope, selected }, models);
    } catch (problem) {
      setError(problem.message);
      return;
    }
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      onCreated(await customerApi.createKey(body, csrfToken));
    } catch (problem) {
      if (problem.status === 401) onExpired(true);
      else if (problem.code === 'invalid_key_models') {
        setError('项目的模型授权已更新，请重新确认选择。');
        reload((value) => value + 1);
      } else if (problem.code === 'invalid_key_expiry') setError('到期时间已无效，请重新选择。');
      else setError(requestErrorMessage(problem));
    } finally {
      submitting.current = false;
      setBusy(false);
    }
  }

  return (
    <dialog ref={dialog} className="key-create-dialog" aria-labelledby="create-key-title"
      onCancel={(event) => { event.preventDefault(); cancel(); }}>
      <form onSubmit={create} onChange={() => setError('')}>
        <header><h2 id="create-key-title">创建 API Key</h2></header>
        <div className="key-create-fields">
          <label className="key-name-label" htmlFor="key-name">Key 名称
            <input id="key-name" name="name" value={name} onChange={(e) => setName(e.target.value)}
              maxLength={100} placeholder="例如，内容后台" required autoFocus disabled={busy} autoComplete="off" />
          </label>
          <fieldset disabled={busy}>
            <legend>有效期</legend>
            <div className="key-lifetimes">
              {keyLifetimes.map(([value, label]) => (
                <label key={value}><input type="radio" name="lifetime" value={value} checked={lifetime === value}
                  onChange={() => setLifetime(value)} /><span>{label}</span></label>
              ))}
            </div>
            {lifetime === 'custom' && <label className="key-expiry-label">
              到期时间（北京时间）
              <input type="datetime-local" value={customExpiry} required min={beijingMinute(Date.now())}
                onChange={(e) => setCustomExpiry(e.target.value)} />
            </label>}
          </fieldset>
          <fieldset disabled={busy}>
            <legend>可用模型</legend>
            <div className="key-scope-options">
              <label><input type="radio" name="scope" checked={scope === 'all'} onChange={() => setScope('all')} />
                <span>项目全部模型<small>随项目授权更新</small></span></label>
              <label><input type="radio" name="scope" checked={scope === 'selected'} onChange={() => setScope('selected')} />
                <span>指定模型<small>只允许勾选的模型</small></span></label>
            </div>
            {scope === 'selected' && <div className="key-model-picker">
              {catalogError ? <p role="alert">{catalogError} <button type="button" className="key-retry"
                onClick={() => reload((value) => value + 1)}>重新加载</button></p>
                : models == null ? <p role="status">正在加载项目模型…</p>
                : models.length === 0 ? <p>当前项目没有可选模型。</p>
                : <>
                  <p aria-live="polite">{selected.length ? `已选 ${selected.length} 个模型` : '请至少勾选一个模型'}</p>
                  {modelGroups.map(([type, title]) => {
                    const items = models.filter((m) => m.type === type);
                    if (!items.length) return null;
                    return <fieldset key={type} className="key-model-group">
                      <legend>{title}</legend>
                      {items.map(({ id }) => <label key={id}>
                        <input type="checkbox" checked={selected.includes(id)} onChange={(e) => {
                          const checked = e.target.checked;
                          setSelected((ids) => checked ? [...ids, id] : ids.filter((item) => item !== id));
                        }} />
                        <code>{id}</code>
                      </label>)}
                    </fieldset>;
                  })}
                </>}
            </div>}
          </fieldset>
          {error && <p role="alert" className="message error">{error}</p>}
        </div>
        <footer>
          <button type="button" className="button secondary" onClick={cancel} disabled={busy}>取消</button>
          <button type="submit" className="button primary" disabled={busy || (scope === 'selected' && !models?.length)}>
            {busy ? '正在创建…' : '创建 Key'}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
