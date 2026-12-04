import { useState } from 'react';
import { formatUnitPrice, priceKinds, priceTier, priceUnit } from './price-format.js';
import { formatNumber } from './workbench-format.jsx';
import './model-prices.css';

function PriceTable({ kind, models, billed }) {
  const heading = 'prices-' + kind;
  const unit = heading + '-unit';
  return (
    <section className="panel model-price-panel" aria-labelledby={heading}>
      <header className="panel-head">
        <h2 id={heading}>{priceKinds[kind]}模型</h2>
        <span id={unit}>{priceUnit(kind, models[0].unit)}</span>
      </header>
      <table className="model-price-table" aria-labelledby={heading} aria-describedby={unit}>
        <thead>
          <tr>
            <th scope="col" className="price-model-column">模型</th>
            <th scope="col">计费档位</th>
            <th scope="col" className="price-rate">{billed ? '项目单价' : '平台单价'}</th>
            <th scope="col" className="price-rate">官网参考价</th>
          </tr>
        </thead>
        {models.map((model) => (
          <tbody key={model.id}>
            <tr className="price-mobile-model"><th scope="rowgroup" colSpan={3}><code>{model.id}</code></th></tr>
            {model.tiers.map((tier, index) => {
              const rate = billed ? tier.projectUnitPrice : tier.platformUnitPrice;
              const label = priceTier({ ...tier, kind });
              return (
                <tr key={label}>
                  {index === 0 && <th className="price-model-column" scope="rowgroup" rowSpan={model.tiers.length}>
                    <code>{model.id}</code>
                  </th>}
                  <th scope="row">{label}</th>
                  <td className="price-rate">{rate == null ? <span>待定价</span> : <strong>{formatUnitPrice(rate)}</strong>}</td>
                  <td className="price-rate">{formatUnitPrice(tier.officialUnitPrice)}</td>
                </tr>
              );
            })}
          </tbody>
        ))}
      </table>
    </section>
  );
}

export function ModelPriceList({ catalog }) {
  const [selected, setSelected] = useState('all');
  const kinds = Object.keys(priceKinds).filter((kind) => catalog.models.some((model) => model.kind === kind));
  const billed = catalog.payableBps != null;
  if (!kinds.length) return <p className="empty">当前项目暂无可查看的模型价格。</p>;
  return (
    <>
      <div className="model-price-controls">
        <p>{billed
          ? <>本项目按平台单价的 <strong>{formatNumber(catalog.payableBps / 100)}%</strong> 计费。</>
          : '本项目尚未启用计费，可查看平台单价和官网参考价。'}</p>
        <div className="model-price-filters" role="group" aria-label="按模型类型筛选">
          {['all', ...kinds].map((kind) => (
            <button key={kind} type="button" aria-pressed={selected === kind} onClick={() => setSelected(kind)}>
              {kind === 'all' ? '全部模型' : priceKinds[kind]}
            </button>
          ))}
        </div>
      </div>
      {kinds.filter((kind) => selected === 'all' || selected === kind).map((kind) => (
        <PriceTable key={kind} kind={kind} models={catalog.models.filter((model) => model.kind === kind)} billed={billed} />
      ))}
      <p className="model-price-source">官网参考价核对于 {catalog.verifiedOn}。 <a href={catalog.sourceUrl}>查看方舟价目</a></p>
    </>
  );
}
