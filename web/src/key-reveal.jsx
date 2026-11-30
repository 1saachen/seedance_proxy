import { useEffect, useRef, useState } from 'react';
import { formatDate } from './workbench-format.jsx';

export function KeyReveal({ secret, expiresAt, onClose }) {
  const [message, setMessage] = useState('');
  const title = useRef(null);
  useEffect(() => {
    title.current.focus();
  }, []);

  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      setMessage('已复制 API Key。');
    } catch {
      setMessage('剪贴板不可用，请选中并手动复制。');
    }
  }

  return (
    <div className="secret-panel">
      <h3 tabIndex={-1} ref={title}>复制新建的 API Key</h3>
      <p>请妥善保存这枚 Key。关闭后只能看到前缀。</p>
      {expiresAt && <p>到期时间：{formatDate(expiresAt)}（北京时间）</p>}
      <code className="secret-value">{secret}</code>
      <div className="row-actions">
        <button type="button" className="button primary" onClick={copy}>复制 API Key</button>
        <button type="button" className="button secondary" onClick={onClose}>关闭</button>
      </div>
      {message && <p role="status">{message}</p>}
    </div>
  );
}
