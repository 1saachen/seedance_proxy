import { useId, useState } from 'react';
import { keyCreationNotice } from './key-options.js';
import './experience-key.css';

export const businessKeyPattern = /^vap_live_[A-Za-z0-9_-]{43}$/;
const utcTimestamp = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)$/;

export function readTemporaryExperienceKey(response) {
  const secret = response?.secret;
  const expiresAt = response?.key?.expiresAt;
  if (typeof secret !== 'string' || !businessKeyPattern.test(secret)) return null;
  if (typeof expiresAt !== 'string' || !utcTimestamp.test(expiresAt) || !Number.isFinite(Date.parse(expiresAt))) return null;
  return { secret, expiresAt };
}

export function ExperienceKeyOptions({
  draft, inputRef, onDraftChange, onConnect, onCreate, activity, createDisabled, existingHelp, temporaryHelp,
}) {
  const id = useId();
  const [expiresInSeconds, setExpiresInSeconds] = useState(3600);
  const busy = Boolean(activity);
  const cannotCreate = busy || createDisabled;

  return (
    <div className="experience-key-options">
      <form className="experience-key-option" aria-labelledby={id + '-existing'}
        aria-describedby={existingHelp ? id + '-existing-help' : undefined}
        onSubmit={(event) => {
          event.preventDefault();
          onConnect();
        }}>
        <p className="experience-key-option-title" id={id + '-existing'}>输入已有 Key</p>
        {existingHelp && <p className="experience-key-option-help" id={id + '-existing-help'}>{existingHelp}</p>}
        <div className="experience-key-controls">
          <div className="experience-key-field">
            <label htmlFor={id + '-business-key'}>业务 API Key</label>
            <input id={id + '-business-key'} ref={inputRef} type="password" required autoComplete="off" spellCheck={false} value={draft}
              placeholder="vap_live_…" disabled={busy} onChange={(event) => onDraftChange(event.target.value)} />
          </div>
          <button type="submit" className="button secondary" disabled={busy}>
            {activity === 'connect' ? '正在验证…' : '连接 API Key'}
          </button>
        </div>
      </form>
      <form className="experience-key-option" aria-labelledby={id + '-temporary'}
        aria-describedby={id + '-temporary-help'}
        onSubmit={(event) => {
          event.preventDefault();
          if (!cannotCreate) onCreate(expiresInSeconds);
        }}>
        <p className="experience-key-option-title" id={id + '-temporary'}>创建临时 Key</p>
        <p className="experience-key-option-help" id={id + '-temporary-help'}>{keyCreationNotice}{temporaryHelp && <> {temporaryHelp}</>}</p>
        <div className="experience-key-controls">
          <div className="experience-key-field">
            <label htmlFor={id + '-lifetime'}>临时 Key 有效期</label>
            <select id={id + '-lifetime'} value={expiresInSeconds} disabled={cannotCreate}
              onChange={(event) => setExpiresInSeconds(Number(event.target.value))}>
              <option value={900}>15 分钟</option>
              <option value={3600}>1 小时（默认）</option>
              <option value={86400}>24 小时</option>
            </select>
          </div>
          <button type="submit" className="button secondary" disabled={cannotCreate}>
            {activity === 'create' ? '正在创建…' : '创建临时 Key'}
          </button>
        </div>
      </form>
    </div>
  );
}
