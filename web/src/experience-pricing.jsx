import { useEffect, useState } from 'react';
import { customerApi } from './api.js';

const yuanFormat = new Intl.NumberFormat('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 6 });

function estimateAmount(quote) {
  const { minMicros, maxMicros } = quote;
  if (quote.status === 'unbilled') return '项目未计费';
  if (quote.status !== 'estimated' || !Number.isSafeInteger(maxMicros)) return '暂无法估算';
  const maximum = `¥${yuanFormat.format(maxMicros / 1_000_000)}`;
  if (minMicros === null) return `参考上限 ${maximum}`;
  if (minMicros === maxMicros) return maximum;
  return `¥${yuanFormat.format(minMicros / 1_000_000)}–${maximum}`;
}

export function PriceEstimate({ inputs, csrfToken, assumption, emptyMessage = '请先填写有效的生成参数。' }) {
  const [snapshot, setSnapshot] = useState(null);
  const [revision, setRevision] = useState(0);
  const query = inputs ? JSON.stringify(inputs) : '';
  useEffect(() => {
    if (!query) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const quote = await customerApi.priceEstimate(JSON.parse(query), csrfToken, controller.signal);
        if (!controller.signal.aborted) setSnapshot({ query, revision, quote });
      } catch {
        if (!controller.signal.aborted) setSnapshot({ query, revision, error: true });
      }
    }, 300);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [query, csrfToken, revision]);
  const state = snapshot?.query === query && snapshot.revision === revision ? snapshot : null;
  let amount = query ? '正在查询…' : '—';
  if (state?.quote) amount = estimateAmount(state.quote);
  if (state?.error) amount = '暂无法查询';
  return (
    <div className="experience-price" aria-live="polite">
      <div><span>本次费用预估</span><strong>{amount}</strong></div>
      {!query && <small>{emptyMessage}</small>}
      {state?.quote?.detail && <small>{state.quote.detail}</small>}
      {state?.quote?.status === 'estimated' && assumption && <small>{assumption}</small>}
      {state && (state.error || !['estimated', 'unbilled'].includes(state.quote?.status)) && (
        <button type="button" className="button secondary" onClick={() => setRevision((value) => value + 1)}>重新估价</button>
      )}
    </div>
  );
}

export function CallCharge({ id }) {
  const [snapshot, setSnapshot] = useState(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!id) return;
    const controller = new AbortController();
    customerApi.callCharge(id, controller.signal).then(
      (charge) => {
        if (!controller.signal.aborted) setSnapshot({ id, revision, charge: charge?.id === id ? charge : null });
      },
      () => { if (!controller.signal.aborted) setSnapshot({ id, revision, charge: null }); },
    );
    return () => controller.abort();
  }, [id, revision]);
  const current = snapshot?.id === id && snapshot?.revision === revision ? snapshot : null;
  const charge = current?.charge;
  let label = !id || current ? '暂无法查询' : '正在查询…';
  if (charge?.status === 'priced' && /^\d+(?:\.\d+)?$/.test(charge.amount)) label = `¥${charge.amount}`;
  if (charge?.status === 'pending') label = '待计价';
  if (charge?.status === 'unbilled') label = '项目未计费';
  return (
    <div className="experience-charge">
      <span aria-live="polite">本次计费金额 <strong>{label}</strong></span>
      {id && current && (!charge || charge.status === 'pending') && (
        <button type="button" className="text-button" onClick={() => setRevision(revision + 1)}>刷新费用</button>
      )}
      <a href="#billing?usage=1">查看调用记录</a>
    </div>
  );
}
