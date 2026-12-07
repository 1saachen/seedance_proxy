import { useEffect, useRef, useState } from 'react';
import { customerApi, requestErrorMessage } from './api.js';
import { beijingMinute, keyCreateBody, keyCreationNotice, keyLifetimes, keyUpdateBody } from './key-options.js';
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

export function KeyIpScope({ addresses }) {
  if (!addresses?.length) return '不限';
  if (addresses.length === 1) return <code>{addresses[0]}</code>;
  return <details className="key-scope-details">
    <summary>{addresses.length} 条白名单</summary>
    <ul>{addresses.map((ip) => <li key={ip}><code>{ip}</code></li>)}</ul>
  </details>;
}

export function KeySettingsDialog({ editingKey, csrfToken, onExpired, onSaved, onClose }) {
  const dialog = useRef(null);
  const nameInput = useRef(null);
  const submitting = useRef(false);
  const [name, setName] = useState(editingKey?.name || '');
  const [limitIp, setLimitIp] = useState(Boolean(editingKey?.ipAllowlist?.length));
  const [ipText, setIpText] = useState((editingKey?.ipAllowlist || []).join('\n'));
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
      const form = { name, lifetime, customExpiry, scope, selected, limitIp, ipText };
      body = editingKey ? keyUpdateBody(form, editingKey) : keyCreateBody(form, models);
    } catch (problem) {
      setError(problem.message);
      return;
    }
    if (editingKey && !Object.keys(body).length) { cancel(); return; }
    submitting.current = true;
    setBusy(true);
    setError('');
    try {
      onSaved(editingKey ? await customerApi.updateKey(editingKey.id, body, csrfToken) : await customerApi.createKey(body, csrfToken));
    } catch (problem) {
      if (problem.status === 401) onExpired(true);
      else if (problem.code === 'key_name_conflict') {
        setError('当前项目已有同名的有效 Key，请换一个名称。');
        requestAnimationFrame(() => nameInput.current?.focus());
      } else if (problem.code === 'invalid_key_ip_allowlist') {
        setError('白名单格式有误。请填写 IP 地址或 CIDR 网段，网段请使用网络地址，例如 192.0.2.0/24。');
      } else if (problem.code === 'invalid_key_models') {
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
      aria-describedby={editingKey ? undefined : 'key-secret-notice'}
      onCancel={(event) => { event.preventDefault(); cancel(); }}>
      <form onSubmit={create} onChange={() => setError('')}>
        <header><h2 id="create-key-title">{editingKey ? 'Key 设置' : '创建 API Key'}</h2>
          {!editingKey && <p id="key-secret-notice">{keyCreationNotice}</p>}
        </header>
        <div className="key-create-fields">
          <label className="key-name-label" htmlFor="key-name">Key 名称
            <input id="key-name" ref={nameInput} name="name" value={name} aria-describedby="key-name-help" onChange={(e) => setName(e.target.value)}
              maxLength={100} placeholder="例如，内容后台" required autoFocus disabled={busy} autoComplete="off" />
          </label>
          <p id="key-name-help" className="key-field-hint">同一项目中的有效 Key 不能重名。</p>
          {!editingKey && <><fieldset disabled={busy}>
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
          </fieldset></>}
          <fieldset className="key-ip-field" disabled={busy}>
            <legend>IP 白名单</legend>
            <label className="key-ip-toggle">
              <input type="checkbox" checked={limitIp} onChange={(e) => setLimitIp(e.target.checked)} />
              仅允许指定来源 IP
            </label>
            {limitIp ? <label className="key-ip-entries">允许的 IP 地址或 CIDR 网段
              <textarea value={ipText} onChange={(e) => setIpText(e.target.value)} rows={3}
                aria-describedby="key-ip-help" spellCheck={false} placeholder={'203.0.113.10\n2001:db8:42::/48'} />
              <small id="key-ip-help">填写调用方的出口 IPv4、IPv6 或网段，每行一个，也可用逗号分隔。</small>
            </label> : <p className="key-ip-help">持有这枚 Key 的应用可从任意 IP 调用。</p>}
          </fieldset>
        </div>
        {error && <p role="alert" className="message error key-form-error">{error}</p>}
        <footer>
          <button type="button" className="button secondary" onClick={cancel} disabled={busy}>取消</button>
          <button type="submit" className="button primary" disabled={busy || (scope === 'selected' && !models?.length)}>
            {editingKey ? (busy ? '正在保存…' : '保存设置') : (busy ? '正在创建…' : '创建 Key')}
          </button>
        </footer>
      </form>
    </dialog>
  );
}
