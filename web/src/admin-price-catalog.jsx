import { DataTable } from './admin-ui.jsx';
import { formatDate } from './workbench-format.jsx';

export const priceKinds = { text: '文本', image: '图片', video: '视频' };
export const priceScopes = { all: '全部模型', ...priceKinds };

export function priceUnit(kind, unit) {
  if (unit === 'image') return '元 / 张';
  return kind === 'video' ? '元 / 百万输出 Token' : '元 / 百万 Token';
}

export function priceTier(row) {
  if (row.kind !== 'video') return row.meterLabel;
  return row.resolution + (row.containsVideoInput ? ' · 有视频输入' : ' · 无视频输入');
}

function catalogPrice(value) {
  if (value == null) return '未设置';
  return '¥' + String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1');
}

function ModelPrices({ rows, onEditTier, onEditModel }) {
  const model = rows[0];
  return (
    <section className="admin-catalog-model" aria-label={model.label}>
      <header className="admin-catalog-model-heading">
        <div>
          <h3>{model.label}</h3>
          <p>{priceKinds[model.kind]} · {priceUnit(model.kind, model.unit)}</p>
        </div>
        <button type="button" className="button secondary" onClick={() => onEditModel(model)}>按此模型调价</button>
      </header>
      <DataTable label={model.label + ' 计费档位'} tableClass="admin-catalog-table"
        headings={['计费档位', '官网价', '当前平台价', '操作']}>
        {rows.map((row) => (
          <tr key={row.meter ?? [row.resolution, row.containsVideoInput].join(':')}>
            <td>{priceTier(row)}</td>
            <td><span className="admin-catalog-mobile-label" aria-hidden="true">官网价</span>{catalogPrice(row.officialUnitPrice)}</td>
            <td>
              <span className="admin-catalog-mobile-label" aria-hidden="true">当前平台价</span>
              <strong>{catalogPrice(row.unitPrice)}</strong>
              {row.nextEffectiveAt && <small>下次生效 {formatDate(row.nextEffectiveAt)}</small>}
            </td>
            <td><button className="admin-tier-action" type="button" onClick={() => onEditTier(row)}
              aria-label={row.label + ' ' + priceTier(row) + ' 设置单价'}>设置单价</button></td>
          </tr>
        ))}
      </DataTable>
    </section>
  );
}

export function PriceCatalog({ catalog, kind, onChangeKind, onEditTier, onEditModel }) {
  const models = new Map();
  const categories = kind === 'all' ? Object.keys(priceKinds) : [kind];
  for (const category of categories) {
    for (const row of catalog.items.filter((item) => item.kind === category)) {
      if (!models.has(row.upstreamModel)) models.set(row.upstreamModel, []);
      models.get(row.upstreamModel).push(row);
    }
  }
  return (
    <section aria-label="模型价格目录">
      <div className="admin-catalog-toolbar">
        <div className="admin-price-filter" role="group" aria-label="目录模型分类">
          {Object.entries(priceScopes).map(([id, label]) => (
            <button key={id} type="button" className={'button ' + (kind === id ? 'primary' : 'secondary')}
              aria-pressed={kind === id} onClick={() => onChangeKind(id)}>{label}</button>
          ))}
        </div>
        <p><a href={catalog.sourceUrl} target="_blank" rel="noreferrer">火山方舟官网价</a> · 核验于 {catalog.verifiedOn}</p>
      </div>
      <div className="admin-panel admin-panel-body">
        {Array.from(models, ([id, rows]) => (
          <ModelPrices key={id} rows={rows} onEditTier={onEditTier} onEditModel={onEditModel} />
        ))}
        {!models.size && <p className="admin-state">暂无可查看的模型档位。</p>}
      </div>
    </section>
  );
}
