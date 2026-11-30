import { formatNumber } from './workbench-format.jsx';
import './billing-lines.css';

export const billingModelKinds = { video: '视频', text: '文本', image: '图片' };

const pricingUnits = {
  million_tokens: { price: '百万 Token', count: 'Token' },
  image: { price: '张', count: '张' },
};

export function BillingUsage({ item, modality = item.modality ?? 'video' }) {
  if (modality === 'video') return item.outputTokens == null ? '—' : `${formatNumber(item.outputTokens)} Token`;
  const counts = modality === 'image'
    ? [['参考图', item.inputImages], ['生成图', item.generatedImages]]
    : [['输入 Token', item.promptTokens], ['输出 Token', item.outputTokens], ['命中缓存', item.cachedPromptTokens]];
  return (
    <dl className="billing-line-usage">
      {counts.map(([label, count]) => (
        <div key={label}><dt>{label}</dt><dd>{formatNumber(count)}</dd></div>
      ))}
    </dl>
  );
}

export function BillingPricing({ item }) {
  if (!item.components?.length) {
    if (item.unitPrice != null) return <>{item.unitPrice} 元／百万 Token</>;
    return item.components?.length === 0 && item.modality !== 'video' ? '无计价项' : '—';
  }
  return (
    <details className="billing-line-pricing">
      <summary>查看 {item.components.length} 个计价项</summary>
      <ul>
        {item.components.map((component) => {
          const unit = pricingUnits[component.unit];
          return (
            <li key={component.meter}>
              {component.meterLabel ?? component.meter}
              <small>{formatNumber(component.quantity)} {unit?.count} × {component.unitPrice} 元／{unit?.price}</small>
            </li>
          );
        })}
      </ul>
    </details>
  );
}
