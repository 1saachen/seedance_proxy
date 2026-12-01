import { useCallback, useState } from 'react';
import { adminApi } from './admin-api.js';
import { ProjectTerms, Statements, Usage } from './admin-billing.jsx';
import { DataTable, Dialog, LoadState, Message, Pager, useAdminMutation, useAdminQuery, yuan } from './admin-ui.jsx';
import { formatDate, formatNumber, Status } from './workbench-format.jsx';

function CreateCustomer({ csrfToken, onClose, onCreated, onExpired }) {
  const mutation = useAdminMutation(onExpired);

  async function submit(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const item = await mutation.run(() => adminApi.createProject({
      email: fields.get('email').trim(),
      password: fields.get('password'),
    }, csrfToken));
    if (item) {
      form.reset();
      onCreated(item);
    }
  }

  return (
    <Dialog title="开通客户" onClose={onClose} busy={mutation.busy}>
      <form className="admin-form" onSubmit={submit}>
        <label className="admin-field">客户邮箱
          <input name="email" type="email" required maxLength={254} autoComplete="off" autoFocus />
        </label>
        <label className="admin-field">初始密码
          <input name="password" type="password" required minLength={8} maxLength={128}
            autoComplete="new-password" aria-describedby="admin-new-customer-hint" />
        </label>
        <small id="admin-new-customer-hint">使用 8 至 128 个字符。开通后，客户可通过该邮箱登录工作台。</small>
        <Message error={mutation.error} />
        <div className="admin-form-actions">
          <button type="button" className="button secondary" disabled={mutation.busy} onClick={onClose}>取消</button>
          <button className="button primary" disabled={mutation.busy}>
            {mutation.busy ? '正在开通…' : '确认开通'}
          </button>
        </div>
      </form>
    </Dialog>
  );
}

function KeyLimitField({ label, name, limit, max }) {
  return (
    <label className="admin-field">
      {label}
      <input name={name} type="number" min={1} max={max} step={1}
        defaultValue={limit ?? ''} aria-describedby={'key-limit-hint-' + name} />
      <small id={'key-limit-hint-' + name}>填写 1 至 {formatNumber(max)} 的整数，留空表示不限。</small>
    </label>
  );
}

function KeyLimitsDialog({ projectId, apiKey, csrfToken, onExpired, onClose, onSaved }) {
  const mutation = useAdminMutation(onExpired);

  async function save(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    const concurrency = fields.get('concurrencyLimit');
    const rpm = fields.get('rpmLimit');
    const updated = await mutation.run(() => adminApi.updateKeyLimits(projectId, apiKey.id, {
      concurrencyLimit: concurrency === '' ? null : Number(concurrency),
      rpmLimit: rpm === '' ? null : Number(rpm),
    }, csrfToken));
    if (updated) onSaved(updated);
  }

  return (
    <Dialog title="调整业务 Key 限额" onClose={onClose} busy={mutation.busy}>
      <form className="admin-form" onSubmit={save}>
        <p className="admin-key-name">{apiKey.name} <code>{apiKey.prefix}</code></p>
        <p className="admin-key-limit-note">文本、图片和视频共用同一个并发上限。</p>
        <KeyLimitField label="共享并发上限" name="concurrencyLimit" limit={apiKey.concurrencyLimit} max={1000} />
        <KeyLimitField label="每分钟请求上限（RPM）" name="rpmLimit" limit={apiKey.rpmLimit} max={60000} />
        <Message error={mutation.error} />
        <div className="admin-form-actions">
          <button type="button" className="button secondary" disabled={mutation.busy} onClick={onClose}>取消</button>
          <button className="button primary" disabled={mutation.busy}>{mutation.busy ? '正在保存…' : '保存限额'}</button>
        </div>
      </form>
    </Dialog>
  );
}

function keyUsage(count, limit) {
  return formatNumber(count) + ' / ' + (limit == null ? '不限' : formatNumber(limit));
}

function KeyConcurrency({ apiKey }) {
  return (
    <td className="admin-key-usage">
      <strong>{keyUsage(apiKey.activeConcurrentRequests, apiKey.concurrencyLimit)}</strong>
      <small className="admin-key-breakdown">
        <span>文本 {formatNumber(apiKey.activeTextRequests)}</span>
        <span>图片 {formatNumber(apiKey.activeImageRequests)}</span>
        <span>视频 {formatNumber(apiKey.activeTasks)}</span>
      </small>
    </td>
  );
}

function ProjectKeys({ projectId, onExpired, csrfToken }) {
  const load = useCallback((signal) => adminApi.keys(projectId, signal), [projectId]);
  const resource = useAdminQuery(load, onExpired);
  const refresh = useAdminMutation(onExpired);
  const [snapshot, setSnapshot] = useState(null);
  const [editing, setEditing] = useState(null);
  const [notice, setNotice] = useState('');

  async function refreshKeys() {
    setNotice('');
    const result = await refresh.run(() => adminApi.keys(projectId));
    if (result) {
      setSnapshot(result.keys);
      setNotice('业务 Key 用量已刷新。');
    }
  }

  function saved(updated) {
    setSnapshot((previous) =>
      (previous ?? resource.data.keys).map((item) => item.id === updated.id ? updated : item),
    );
    setEditing(null);
    setNotice('业务 Key 限额已保存。');
  }

  return (
    <>
      <div className="admin-toolbar">
        <div>
          <h3>业务 Key</h3>
          <p>进行中的文本请求、图片生成和视频任务共享并发额度。RPM 统计近 60 秒内通过 Key 限流检查的业务 API 请求。</p>
        </div>
        <button type="button" className="button secondary" disabled={!resource.data || refresh.busy} onClick={refreshKeys}>
          {refresh.busy ? '正在刷新…' : '刷新用量'}
        </button>
      </div>
      <Message error={refresh.error} notice={notice} />
      <LoadState resource={resource}>{({ keys }) => (
        <DataTable label="项目业务 Key" tableClass="admin-key-table"
          headings={['名称 / 前缀', '状态', '共享并发', '最近 60 秒请求', '创建时间', '到期时间', '操作']}
          empty="该项目还未创建业务 Key。">
          {(snapshot ?? keys).map((key) => (
            <tr key={key.id}>
              <td>{key.name}<small><code>{key.prefix}</code></small></td>
              <td><Status value={key.status} /></td>
              <KeyConcurrency apiKey={key} />
              <td className="admin-key-usage">{keyUsage(key.requestsLastMinute, key.rpmLimit)}</td>
              <td>{formatDate(key.createdAt)}</td>
              <td>{formatDate(key.expiresAt)}</td>
              <td>{key.status === 'active' ? (
                <button type="button" className="button secondary" disabled={refresh.busy}
                  onClick={() => setEditing(key)} aria-label={'调整限额：' + key.name}>调整限额</button>
              ) : '—'}</td>
            </tr>
          ))}
        </DataTable>
      )}</LoadState>
      {editing && <KeyLimitsDialog projectId={projectId} apiKey={editing} csrfToken={csrfToken}
        onExpired={onExpired} onClose={() => setEditing(null)} onSaved={saved} />}
    </>
  );
}

function ProjectModelAccess({ project, csrfToken, onExpired, onSaved }) {
  const mutation = useAdminMutation(onExpired);
  const [notice, setNotice] = useState('');
  const enabled = project.seedanceEnabled === true;

  async function save() {
    setNotice('');
    const result = await mutation.run(() => adminApi.updateModelAccess(project.id, !enabled, csrfToken));
    if (result) {
      onSaved(project.id, result.seedanceEnabled);
      setNotice(result.seedanceEnabled ? 'Seedance 已授权。' : 'Seedance 授权已撤销。');
    }
  }

  return (
    <>
      <div className="admin-toolbar">
        <div>
          <h3>Seedance 视频模型</h3>
          <p>{enabled ? '已授权' : '未授权'}。授权包含视频 API、体验入口、素材管理和视频开发者文档。</p>
          <p>适用于此客户项目下的所有业务 Key。</p>
        </div>
        <button type="button" className={`button ${enabled ? 'secondary' : 'primary'}`} onClick={save}
          disabled={mutation.busy}>{mutation.busy ? '正在保存…' : enabled ? '撤销授权' : '授权 Seedance'}</button>
      </div>
      <Message error={mutation.error} notice={notice} />
    </>
  );
}

function SpendControls({ projectId, initial, csrfToken, onExpired }) {
  const [controls, setControls] = useState(initial);
  const [budget, setBudget] = useState(initial.monthlyBudget ?? '');
  const [confirming, setConfirming] = useState(false);
  const [notice, setNotice] = useState('');
  const mutation = useAdminMutation(onExpired);
  const { paused, month, monthlyBudget, usedAmount, reservedAmount, unknownCount } = controls;
  const pauseLabel = paused ? '恢复推理' : '紧急停用推理';
  const budgetChanged = budget !== (monthlyBudget ?? '');

  async function refresh() {
    const result = await mutation.run(() => adminApi.spendControls(projectId));
    if (!result) return;
    setControls(result);
    if (!budgetChanged) setBudget(result.monthlyBudget ?? '');
    setNotice('项目费用已刷新。');
  }

  async function saveBudget(event) {
    event.preventDefault();
    if (!budgetChanged) return;
    const result = await mutation.run(() => adminApi.updateSpendControls(projectId, {
      monthlyBudget: budget === '' ? null : budget,
    }, csrfToken));
    if (!result) return;
    setControls(result);
    setBudget(result.monthlyBudget ?? '');
    setNotice('月度费用上限已保存。');
  }

  async function changePause() {
    const result = await mutation.run(() => adminApi.updateSpendControls(projectId, { paused: !paused }, csrfToken));
    if (!result) return;
    setControls(result);
    if (!budgetChanged) setBudget(result.monthlyBudget ?? '');
    setConfirming(false);
    setNotice(result.paused ? '该项目已停用新推理。' : '该项目已恢复推理。');
  }

  return (
    <>
      <div className="admin-toolbar">
        <div>
          <h3>项目费用控制</h3>
          <p>{month} · 北京时间自然月 · 按方舟官方刊例价估算，自费用控制功能上线起累计。</p>
        </div>
        <button type="button" className="button secondary" disabled={mutation.busy} onClick={refresh}>刷新额度</button>
      </div>
      <dl className="admin-metrics">
        <div><dt>推理状态</dt><dd>{paused ? '已停用' : '已启用'}</dd></div>
        <div><dt>月度上限</dt><dd>{monthlyBudget == null ? '不限' : yuan(monthlyBudget)}</dd></div>
        <div><dt>已用估算</dt><dd>{yuan(usedAmount)}</dd></div>
        <div><dt>预留额度</dt><dd>{yuan(reservedAmount)}</dd></div>
      </dl>
      {unknownCount > 0 && (
        <p className="admin-notice" role="status">{formatNumber(unknownCount)} 笔费用待核对。设有月度上限的项目在费用无法估算时将停止受理新推理。</p>
      )}
      <form className="admin-form" onSubmit={saveBudget}>
        <label className="admin-field">月度费用上限（元）
          <input name="monthlyBudget" inputMode="decimal" pattern="[0-9]{1,9}([.][0-9]{1,6})?" maxLength={16}
            value={budget} onChange={(event) => setBudget(event.target.value)} disabled={mutation.busy}
            autoComplete="off" aria-describedby="admin-project-budget-hint" />
          <small id="admin-project-budget-hint">所有业务 Key 共同使用此上限。最多输入 9 位整数和 6 位小数。留空不限，填 0 阻止新推理。</small>
        </label>
        <div className="admin-form-actions">
          <button type="button" className={`button ${paused ? 'secondary' : 'danger'}`} disabled={mutation.busy}
            onClick={() => setConfirming(true)}>{pauseLabel}</button>
          <button className="button primary" disabled={mutation.busy || !budgetChanged}>保存上限</button>
        </div>
      </form>
      {!confirming && <Message error={mutation.error} notice={notice} />}
      {confirming && (
        <Dialog title={pauseLabel} onClose={() => setConfirming(false)} busy={mutation.busy}>
          <p>{paused ? '恢复后，新请求继续受项目月度费用上限约束。' :
            '项目所有业务 Key 的新文本、图片和视频推理将停止受理。已受理请求继续处理，已有视频任务可查询。'}</p>
          <Message error={mutation.error} />
          <div className="admin-form-actions">
            <button type="button" className="button secondary" autoFocus disabled={mutation.busy}
              onClick={() => setConfirming(false)}>取消</button>
            <button type="button" className={`button ${paused ? 'primary' : 'danger'}`} disabled={mutation.busy}
              onClick={changePause}>{mutation.busy ? '正在保存…' : `确认${pauseLabel}`}</button>
          </div>
        </Dialog>
      )}
    </>
  );
}

function ProjectSpend({ projectId, csrfToken, onExpired }) {
  const load = useCallback((signal) => adminApi.spendControls(projectId, signal), [projectId]);
  const resource = useAdminQuery(load, onExpired);
  return (
    <LoadState resource={resource}>{(initial) => (
      <SpendControls projectId={projectId} initial={initial} csrfToken={csrfToken} onExpired={onExpired} />
    )}</LoadState>
  );
}

function ProjectDetail({ project, onExpired, csrfToken, onModelAccessSaved }) {
  const [section, setSection] = useState('usage');
  return (
    <section className="admin-panel admin-project-detail" aria-labelledby="admin-project-email">
      <div className="admin-project-heading">
        <h2 id="admin-project-email">{project.email ?? project.id}</h2>
        <dl className="admin-project-facts">
          <div><dt>项目 ID</dt><dd><code>{project.id}</code></dd></div>
          <div><dt>开通时间</dt><dd>{formatDate(project.createdAt)}</dd></div>
          <div><dt>业务 Key</dt><dd>{project.activeKeys} 枚有效，{project.revokedKeys} 枚已撤销，{project.expiredKeys ?? 0} 枚已过期</dd></div>
        </dl>
      </div>
      <div className="admin-project-tabs" aria-label="项目功能">
        {[
          ['usage', '用量核查'],
          ['statements', '月账单'],
          ['terms', '计费条款'],
          ['spend', '费用控制'],
          ['keys', '业务 Key'],
          ['models', '模型授权'],
        ].map(([id, text]) => (
          <button key={id} type="button" aria-pressed={section === id} onClick={() => setSection(id)}>{text}</button>
        ))}
      </div>
      <div className="admin-panel-body">
        {section === 'usage' && <Usage projectId={project.id} onExpired={onExpired} />}
        {section === 'statements' && <Statements project={project} onExpired={onExpired} csrfToken={csrfToken} />}
        {section === 'terms' && <ProjectTerms projectId={project.id} onExpired={onExpired} csrfToken={csrfToken} />}
        {section === 'spend' && <ProjectSpend projectId={project.id} onExpired={onExpired} csrfToken={csrfToken} />}
        {section === 'keys' && <ProjectKeys projectId={project.id} onExpired={onExpired} csrfToken={csrfToken} />}
        {section === 'models' && <ProjectModelAccess project={project} onExpired={onExpired} csrfToken={csrfToken}
          onSaved={onModelAccessSaved} />}
      </div>
    </section>
  );
}

export function Projects({ onExpired, csrfToken }) {
  const [query, setQuery] = useState({ q: '', page: 1 });
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(null);
  const [creating, setCreating] = useState(false);
  const [notice, setNotice] = useState('');
  const load = useCallback((signal) => adminApi.projects(query.q, query.page, signal), [query]);
  const resource = useAdminQuery(load, onExpired);

  function searchProjects(event) {
    event.preventDefault();
    setQuery({ q: search.trim(), page: 1 });
  }

  function opened(project) {
    setCreating(false);
    setSelected(project);
    setSearch(project.email);
    setQuery({ q: project.email, page: 1 });
    setNotice('客户项目已开通。');
  }

  function updateSelectedAccess(projectId, seedanceEnabled) {
    setSelected((current) => current?.id === projectId ? { ...current, seedanceEnabled } : current);
    resource.reload();
  }

  return (
    <>
      <div className="admin-page-heading">
        <h1>客户项目</h1>
        <button type="button" className="button primary" onClick={() => setCreating(true)}>开通客户</button>
      </div>
      <Message notice={notice} />
      <div className="admin-project-grid">
        <section className="admin-panel admin-project-index" aria-labelledby="admin-projects-label">
          <div className="admin-index-heading">
            <h2 id="admin-projects-label">项目列表</h2>
            <form className="admin-search" onSubmit={searchProjects}>
              <label htmlFor="admin-project-search" className="admin-sr-only">按客户邮箱或项目 ID 搜索</label>
              <input id="admin-project-search" type="search" placeholder="客户邮箱或项目 ID" maxLength={254}
                value={search} onChange={(event) => setSearch(event.target.value)} />
              <button className="button secondary">搜索</button>
            </form>
          </div>
          <LoadState resource={resource}>{({ items, page, pageSize, total }) => (
            <>
              {items.length ? (
                <ul className="admin-project-list">
                  {items.map((project) => (
                    <li key={project.id}>
                      <button type="button" aria-pressed={selected?.id === project.id} onClick={() => setSelected(project)}>
                        <span>{project.email ?? project.id}</span><small>{project.activeKeys} 枚有效 Key</small>
                      </button>
                    </li>
                  ))}
                </ul>
              ) : <p className="admin-state">{query.q ? '没有符合条件的客户项目。' : '还没有客户项目。'}</p>}
              <Pager page={page} pageSize={pageSize} total={total}
                onChange={(next) => setQuery({ q: query.q, page: next })} />
            </>
          )}</LoadState>
        </section>
        {selected ? <ProjectDetail key={selected.id} project={selected} onExpired={onExpired} csrfToken={csrfToken}
          onModelAccessSaved={updateSelectedAccess} /> : (
          <div className="admin-panel admin-project-empty">
            <p>选择一个客户项目，查看用量和月账单。</p>
          </div>
        )}
      </div>
      {creating && <CreateCustomer csrfToken={csrfToken} onExpired={onExpired} onCreated={opened}
        onClose={() => setCreating(false)} />}
    </>
  );
}
