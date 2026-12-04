import { useCallback, useState } from 'react';
import { adminApi } from './admin-api.js';
import {
  beijingTime, DataTable, Dialog, LoadState, Message, Pager, useAdminMutation, useAdminQuery, yuan,
} from './admin-ui.jsx';
import { formatDate, formatNumber } from './workbench-format.jsx';
import { PriceCatalog } from './admin-price-catalog.jsx';
import { priceKinds, priceScopes, priceTier, priceUnit } from './price-format.js';

const auditActions = {
  'admin.created': '创建管理员',
  'auth.login': '管理员登录',
  'auth.login_failed': '管理员登录失败',
  'auth.login_throttled': '管理员登录限流',
  'auth.logout': '管理员退出',
  'customer.create': '开通客户',
  'project.model_access.update': '调整模型授权',
  'project.spend_controls.update': '调整项目费用控制',
  'key.limits.update': '调整业务 Key 限额',
  'billing.statement.confirm': '确认月账单',
  'billing.terms.create': '新增计费条款',
  'billing.price.create': '新增模型价目',
  'billing.price.import': '按火山官网价设置平台价',
};

const auditTargets = {
  admin: '管理员',
  project: '客户项目',
  key: '业务 Key',
  statement: '月账单',
  price: '模型价目',
  price_catalog: '官网价目录',
};

const auditFields = {
  customerId: '客户 ID',
  projectId: '项目 ID',
  month: '账期',
  payableAmount: '应付金额',
  termsVersion: '条款版本',
  effectiveAt: '生效时间',
  enabled: '计费启用',
  payableBps: '应付比例',
  upstreamModel: '上游模型',
  resolution: '输出分辨率',
  containsVideoInput: '包含视频输入',
  unitPrice: '单价',
  version: '目录版本',
  createdCount: '导入项数',
  kind: '模型分类',
  meter: '计费档位',
  unit: '计费单位',
  before: '调整前',
  after: '调整后',
};

function auditValue(key, value) {
  if ((key === 'before' || key === 'after') && typeof value?.seedanceEnabled === 'boolean') {
    return value.seedanceEnabled ? 'Seedance 已授权' : 'Seedance 未授权';
  }
  if ((key === 'before' || key === 'after') && value && Object.hasOwn(value, 'concurrencyLimit')) {
    const concurrency = value.concurrencyLimit == null ? '不限' : formatNumber(value.concurrencyLimit);
    const rpm = value.rpmLimit == null ? '不限' : formatNumber(value.rpmLimit);
    return '并发 ' + concurrency + '，RPM ' + rpm;
  }
  if ((key === 'before' || key === 'after') && typeof value?.paused === 'boolean') {
    const budget = value.monthlyBudget == null ? '不限' : yuan(value.monthlyBudget);
    return '推理' + (value.paused ? '已停用' : '已启用') + '，月度费用上限 ' + budget;
  }
  if (key === 'effectiveAt') return formatDate(value);
  if (key === 'payableBps') return value / 100 + '%';
  if (key === 'kind') return priceScopes[value] || value;
  if (key === 'unit') return value === 'image' ? '按张' : '按百万 Token';
  if (key === 'payableAmount' || key === 'unitPrice') return yuan(value);
  if (typeof value === 'boolean') return value ? '是' : '否';
  return typeof value === 'object' ? JSON.stringify(value) : String(value ?? '—');
}

export function Audit({ onExpired }) {
  const [page, setPage] = useState(1);
  const load = useCallback((signal) => adminApi.audit(page, signal), [page]);
  const resource = useAdminQuery(load, onExpired);
  return (
    <>
      <div className="admin-page-heading"><h1>操作审计</h1></div>
      <section className="admin-panel admin-panel-body" aria-label="审计事件">
        <LoadState resource={resource}>{({ items, total, page, pageSize }) => (
          <>
            <DataTable label="操作审计记录" tableClass="admin-audit-table" headings={['时间（北京时间）', '操作者', '操作', '对象', '详情']}
              empty="暂时没有操作审计记录。">
              {items.map((entry) => {
                const fields = Object.entries(entry.details || {});
                return (
                  <tr key={entry.id}>
                    <td>{formatDate(entry.createdAt)}</td><td>{entry.actor || '—'}</td>
                    <td><strong>{auditActions[entry.action] || entry.action}</strong></td>
                    <td>
                      {auditTargets[entry.targetType] || entry.targetType || '—'}
                      {entry.targetId && <small><code>{entry.targetId}</code></small>}
                    </td>
                    <td>{fields.length ? (
                      <details className="admin-audit-details">
                        <summary>查看详情</summary>
                        <dl>{fields.map(([key, value]) => (
                          <div key={key}><dt>{auditFields[key] || key}</dt><dd>{auditValue(key, value)}</dd></div>
                        ))}</dl>
                      </details>
                    ) : '—'}</td>
                  </tr>
                );
              })}
            </DataTable>
            <Pager page={page} pageSize={pageSize} total={total} onChange={setPage} />
          </>
        )}</LoadState>
      </section>
    </>
  );
}

function PriceForm({ tier, csrfToken, onExpired, onClose, onSaved }) {
  const mutation = useAdminMutation(onExpired);

  async function save(event) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const price = {
      upstreamModel: tier.upstreamModel,
      effectiveAt: beijingTime(form.get('effectiveAt')),
      unitPrice: form.get('unitPrice'),
      source: form.get('source').trim(),
    };
    const item = await mutation.run(() => tier.kind === 'video'
      ? adminApi.createPrice({
        ...price, resolution: tier.resolution, containsVideoInput: tier.containsVideoInput,
      }, csrfToken)
      : adminApi.createGeneralPrice({ ...price, kind: tier.kind, meter: tier.meter }, csrfToken));
    if (item) onSaved();
  }

  return (
    <Dialog title="设置档位单价" onClose={onClose} busy={mutation.busy}>
      <form className="admin-form" onSubmit={save}>
        <div className="admin-price-target">
          <strong>{tier.label}</strong>
          <p>{priceTier(tier)}</p>
        </div>
        <label className="admin-field">平台单价（{priceUnit(tier.kind, tier.unit)}）
          <input name="unitPrice" inputMode="decimal" pattern="[0-9]{1,7}(\.[0-9]{1,6})?"
            required maxLength={14} defaultValue={tier.unitPrice ?? ''} />
        </label>
        <label className="admin-field">生效时间（北京时间）
          <input name="effectiveAt" type="datetime-local" required step="1" />
        </label>
        <label className="admin-field">价目来源
          <input name="source" required maxLength={200} />
        </label>
        <Message error={mutation.error} />
        <div className="admin-form-actions">
          <button type="button" className="button secondary" disabled={mutation.busy} onClick={onClose}>取消</button>
          <button className="button primary" disabled={mutation.busy}>{mutation.busy ? '正在保存…' : '保存价目'}</button>
        </div>
      </form>
    </Dialog>
  );
}

const priceDiff = {
  add: { label: '新增', tone: 'positive' },
  change: { label: '调价', tone: 'neutral' },
  unchanged: { label: '不变', tone: 'neutral' },
  conflict: { label: '冲突', tone: 'negative' },
};

function tomorrowInBeijing() {
  const tomorrow = new Date(Date.now() + 24 * 60 * 60 * 1000);
  const parts = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  }).formatToParts(tomorrow);
  const date = Object.fromEntries(parts.map(({ type, value }) => [type, value]));
  return `${date.year}-${date.month}-${date.day}T00:00`;
}

function toBasisPoints(percentage) {
  const [whole, fraction = ''] = percentage.split('.');
  return Number(whole) * 100 + Number(fraction.padEnd(2, '0'));
}

function PriceImportPreview({ preview, counts, scopeLabel }) {
  return (
    <>
      <div className="admin-price-preview-meta">
        <div>
          <a href={preview.sourceUrl} target="_blank" rel="noreferrer">火山引擎官网计费说明</a>
          <span>核验日期 {preview.verifiedOn} · 目录版本 {preview.version}</span>
        </div>
        <div>
          <p>{scopeLabel} · 官网价的 {preview.payableBps / 100}%</p>
          <span>生效时间 {formatDate(preview.effectiveAt)}</span>
        </div>
      </div>
      <dl className="admin-price-preview-counts" aria-label="本批价目差异">
        {Object.entries(priceDiff).map(([type, { label }]) => (
          <div key={type}><dt>{label}</dt><dd>{counts[type]}</dd></div>
        ))}
      </dl>
      {!preview.canApply ? (
        <p className="admin-error" role="alert">所选时间已有不同单价。请选择其他生效时间并重新预览。</p>
      ) : counts.add + counts.change === 0 ? (
        <p className="admin-state">本批价目均已一致。</p>
      ) : null}
      <DataTable label="平台定价预览" tableClass="admin-price-preview-table"
        headings={['模型 / 计费档位', '官网价', '拟生效平台价', '差异', '下一版本生效']}
        empty="暂无可预览的价目。">
        {preview.items.map((row) => (
          <tr key={[row.kind, row.upstreamModel, row.meter ?? row.resolution, row.containsVideoInput].join(':')}>
            <td>
              <strong>{row.label}</strong>
              <small>{priceKinds[row.kind]} · {priceTier(row)}</small>
              <small>{priceUnit(row.kind, row.unit)}</small>
            </td>
            <td className="admin-amount">{yuan(row.officialUnitPrice)}</td>
            <td className="admin-amount"><strong>{yuan(row.unitPrice)}</strong><small>原 {yuan(row.previousUnitPrice)}</small></td>
            <td><span className={`status ${priceDiff[row.status].tone}`}>{priceDiff[row.status].label}</span></td>
            <td>{formatDate(row.nextEffectiveAt)}</td>
          </tr>
        ))}
      </DataTable>
      {preview.items.some((row) => row.nextEffectiveAt) && (
        <p className="admin-price-import-note">已排期的后续价目仍按原时间生效。</p>
      )}
    </>
  );
}

function VolcenginePriceImport({ model, initialKind, csrfToken, onExpired, onClose, onApplied }) {
  const [selection, setSelection] = useState(() => ({
    effectiveAt: tomorrowInBeijing(), kind: model?.kind ?? initialKind, percentage: '100',
  }));
  const [preview, setPreview] = useState(null);
  const [reviewed, setReviewed] = useState(false);
  const [operation, setOperation] = useState(null);
  const mutation = useAdminMutation(onExpired);
  const counts = { add: 0, change: 0, unchanged: 0, conflict: 0 };
  for (const row of preview?.items ?? []) counts[row.status] += 1;
  const scopeLabel = model?.label ?? priceScopes[selection.kind];
  const scopeMatches = preview?.kind === selection.kind && (preview.upstreamModel ?? null) === (model?.upstreamModel ?? null);
  const canApply = preview?.canApply && scopeMatches && counts.add + counts.change > 0 && !mutation.error;

  function changeSelection(field, value) {
    setSelection((current) => ({ ...current, [field]: value }));
    setPreview(null);
    setReviewed(false);
    setOperation(null);
  }

  async function previewPrices(event) {
    event.preventDefault();
    setOperation('preview');
    setPreview(null);
    setReviewed(false);
    const result = await mutation.run(() => adminApi.previewVolcenginePrices(beijingTime(selection.effectiveAt), {
      kind: selection.kind,
      ...(model && { upstreamModel: model.upstreamModel }),
      payableBps: toBasisPoints(selection.percentage),
    }));
    if (result) setPreview(result);
  }

  async function applyPrices() {
    if (!canApply || !reviewed) return;
    setOperation('apply');
    setReviewed(false);
    const result = await mutation.run(() => adminApi.applyVolcenginePrices({
      effectiveAt: preview.effectiveAt,
      previewToken: preview.previewToken,
      kind: preview.kind,
      ...(model && { upstreamModel: model.upstreamModel }),
      payableBps: preview.payableBps,
    }, csrfToken));
    if (result) onApplied(result);
  }

  return (
    <Dialog title={model ? '按模型调整平台价' : '按官网价批量设置平台价'}
      className="admin-price-import-dialog" onClose={onClose} busy={mutation.busy}>
      {model && <div className="admin-price-target"><strong>{model.label}</strong><p>此模型的全部计费档位</p></div>}
      <p className="admin-price-import-note">项目折扣在平台价上计算。</p>
      <form className="admin-price-import-controls" onSubmit={previewPrices}>
        {!model && <label className="admin-field admin-price-scope">定价范围
          <select name="kind" value={selection.kind} disabled={mutation.busy}
            onChange={(event) => changeSelection('kind', event.target.value)}>
            {Object.entries(priceScopes).map(([id, label]) => <option key={id} value={id}>{label}</option>)}
          </select>
        </label>}
        <label className="admin-field admin-price-ratio">平台价占官网价（%）
          <input name="percentage" type="text" inputMode="decimal" maxLength={7}
            pattern="([0-9]{1,3}(\.[0-9]{1,2})?|1000(\.0{1,2})?)" required value={selection.percentage}
            disabled={mutation.busy} title="输入 0 至 1000，最多两位小数"
            onChange={(event) => changeSelection('percentage', event.target.value)} />
        </label>
        <label className="admin-field">生效时间（北京时间）
          <input name="effectiveAt" type="datetime-local" required step="1"
            value={selection.effectiveAt} disabled={mutation.busy}
            onChange={(event) => changeSelection('effectiveAt', event.target.value)} />
        </label>
        <button className="button secondary" disabled={mutation.busy}>
          {mutation.busy && operation === 'preview' ? '正在预览…' : preview ? '刷新预览' : '预览价目'}
        </button>
      </form>
      {operation && <Message error={mutation.error} />}
      {preview && (scopeMatches
        ? <PriceImportPreview preview={preview} counts={counts} scopeLabel={scopeLabel} />
        : <p className="admin-error" role="alert">预览与所选模型范围不符，请重新预览。</p>)}
      <div className="admin-price-import-footer">
        <label className="admin-price-import-review">
          <input type="checkbox" checked={reviewed} disabled={!canApply || mutation.busy}
            onChange={(event) => setReviewed(event.target.checked)} />
          我已核对{scopeLabel}的价目差异和生效时间
        </label>
        <div className="admin-form-actions">
          <button type="button" className="button secondary" disabled={mutation.busy} onClick={onClose}>取消</button>
          <button type="button" className="button primary" disabled={!canApply || !reviewed || mutation.busy} onClick={applyPrices}>
            {mutation.busy && operation === 'apply' ? '正在保存…' : '确认设置平台价'}
          </button>
        </div>
      </div>
    </Dialog>
  );
}

function PriceHistory({ initialKind, onExpired }) {
  const [kind, setKind] = useState(initialKind === 'all' ? 'video' : initialKind);
  const [page, setPage] = useState(1);
  const load = useCallback((signal) => adminApi.prices(kind, page, signal), [kind, page]);
  const resource = useAdminQuery(load, onExpired);
  const models = resource.data?.models || [];

  return (
    <>
      <div className="admin-price-filter" role="group" aria-label="模型分类">
        {Object.entries(priceKinds).map(([id, label]) => (
          <button key={id} type="button" className={`button ${kind === id ? 'primary' : 'secondary'}`}
            aria-pressed={kind === id} onClick={() => {
            setKind(id);
            setPage(1);
          }}>{label}</button>
        ))}
      </div>
      <section className="admin-panel admin-panel-body" aria-label="模型价目版本">
        <LoadState resource={resource}>{({ items, total, page, pageSize }) => (
          <>
            <DataTable label="模型价目版本" tableClass="admin-price-list"
              headings={['模型 / 版本', '计费档位', '平台单价', '生效时间', '价目来源']}
              empty={`还没有${priceKinds[kind]}模型价目。`}>
              {items.map((item) => (
                <tr key={item.id}>
                  <td>
                    {models.find((model) => model.id === item.upstreamModel)?.label || item.upstreamModel}
                    <small>价目版本 {item.id}</small>
                  </td>
                  <td>{priceTier({ ...item, kind })}</td>
                  <td className="admin-amount">{yuan(item.unitPrice)}<small>{priceUnit(kind, item.unit)}</small></td>
                  <td>{formatDate(item.effectiveAt)}</td><td>{item.source}</td>
                </tr>
              ))}
            </DataTable>
            <Pager page={page} pageSize={pageSize} total={total} onChange={setPage} />
          </>
        )}</LoadState>
      </section>
    </>
  );
}

export function Prices({ onExpired, csrfToken }) {
  const [view, setView] = useState('catalog');
  const [kind, setKind] = useState('all');
  const [dialog, setDialog] = useState(null);
  const [notice, setNotice] = useState('');
  const catalog = useAdminQuery(adminApi.priceCatalog, onExpired);

  function refreshPrices(message) {
    setDialog(null);
    setNotice(message);
    catalog.reload();
  }

  return (
    <>
      <div className="admin-page-heading admin-catalog-heading">
        <h1>模型价目</h1>
        {view === 'catalog' && <button type="button" className="button primary"
          onClick={() => setDialog({ type: 'import' })}>按官网价批量设置</button>}
      </div>
      <div className="admin-project-tabs admin-catalog-tabs" role="group" aria-label="价目视图">
        {[['catalog', '价格目录'], ['history', '版本历史']].map(([id, label]) => (
          <button key={id} type="button" aria-pressed={view === id} onClick={() => setView(id)}>{label}</button>
        ))}
      </div>
      <Message notice={notice} />
      {view === 'catalog'
        ? <LoadState resource={catalog}>{(data) => (
          <PriceCatalog catalog={data} kind={kind} onChangeKind={setKind}
            onEditTier={(tier) => setDialog({ type: 'manual', tier })}
            onEditModel={(model) => setDialog({ type: 'import', model })} />
        )}</LoadState>
        : <PriceHistory initialKind={kind} onExpired={onExpired} />}
      {dialog?.type === 'manual' && <PriceForm tier={dialog.tier} csrfToken={csrfToken} onExpired={onExpired}
        onClose={() => setDialog(null)} onSaved={() => refreshPrices(dialog.tier.label + ' 的档位单价已保存。')} />}
      {dialog?.type === 'import' && <VolcenginePriceImport model={dialog.model} initialKind={kind} csrfToken={csrfToken} onExpired={onExpired}
        onClose={() => setDialog(null)} onApplied={({ createdCount, skippedCount }) => (
          refreshPrices(`已设置 ${createdCount} 项平台价，跳过 ${skippedCount} 项未变化价目。`)
        )} />}
    </>
  );
}
