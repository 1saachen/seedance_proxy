import { useCallback, useEffect, useRef, useState } from 'react';
import { QRCodeSVG } from 'qrcode.react';
import { customerApi, requestErrorMessage } from './api.js';
import { formatDate } from './workbench-format.jsx';
import './wallet.css';

const currency = new Intl.NumberFormat('zh-CN', { style: 'currency', currency: 'CNY' });
const money = (fen) => currency.format(fen / 100);

function orderLabel(order) {
  if (order.status === 'paid') return '已到账';
  if (order.status === 'closed') return '已关闭';
  if (Date.parse(order.expiresAt) <= Date.now() || !order.codeUrl) return '待核实';
  return '待支付';
}

function readSaved(key) {
  try {
    return JSON.parse(sessionStorage.getItem(key));
  } catch {
    return null;
  }
}

function remember(key, value) {
  try {
    if (value) sessionStorage.setItem(key, JSON.stringify(value));
    else sessionStorage.removeItem(key);
  } catch {
    // In-memory retries still work when the browser disables session storage.
  }
}

export default function Wallet({ projectId, csrfToken, onExpired }) {
  const attemptKey = `richproxy.wallet.attempt.${projectId}`;
  const orderKey = `richproxy.wallet.order.${projectId}`;
  const [attempt, setAttempt] = useState(() => {
    const saved = readSaved(attemptKey);
    return typeof saved?.requestId === 'string' && Number.isSafeInteger(saved.amountFen) ? saved : null;
  });
  const [initialId] = useState(() => {
    const saved = readSaved(orderKey);
    return !attempt && typeof saved === 'string' ? saved : null;
  });
  const [wallet, setWallet] = useState(null);
  const [selectedAmount, setSelectedAmount] = useState(attempt?.amountFen);
  const [activeId, setActiveId] = useState(initialId);
  const [lastResult, setLastResult] = useState(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [, updateClock] = useState(0);
  const inFlight = useRef(null);
  const order = wallet?.orders.find((item) => item.id === activeId) ?? (lastResult?.id === activeId ? lastResult : null);
  const pending = order?.status === 'pending';
  const expiry = Date.parse(order?.expiresAt);
  const withinPaymentWindow = expiry > Date.now();
  const scannable = wallet?.enabled && pending && order.codeUrl && withinPaymentWindow;
  const amount = wallet?.amountOptionsFen.includes(selectedAmount) ? selectedAmount : wallet?.amountOptionsFen[0];

  const run = useCallback(async (action, operation, failureHint = '') => {
    if (inFlight.current) return;
    const controller = new AbortController();
    inFlight.current = controller;
    setBusy(action);
    setError('');
    try {
      await operation(controller.signal);
    } catch (problem) {
      if (!controller.signal.aborted) {
        if (problem.status === 401) onExpired(true);
        else setError((!problem.status || problem.status >= 500) && failureHint ? failureHint : requestErrorMessage(problem));
      }
    } finally {
      if (inFlight.current === controller) {
        inFlight.current = null;
        setBusy('');
      }
    }
  }, [onExpired]);

  const selectOrder = useCallback((id) => {
    setActiveId(id);
    remember(orderKey, id);
    setError('');
  }, [orderKey]);

  const load = useCallback((id) => run('load', async (signal) => {
    const result = await customerApi.wallet(signal);
    setWallet(result);
    if (id && result.enabled && !result.orders.some((item) => item.id === id)) {
      // The selected order may have fallen outside the twenty most recent records.
      try {
        const recovered = await customerApi.refreshTopup(id, csrfToken, signal);
        setLastResult(recovered);
        if (recovered.status === 'paid') setWallet(await customerApi.wallet(signal));
      } catch (problem) {
        if (problem.status !== 404) throw problem;
        selectOrder(null);
      }
    }
  }), [csrfToken, run, selectOrder]);

  useEffect(() => {
    load(initialId);
    return () => {
      inFlight.current?.abort();
      inFlight.current = null;
    };
  }, [initialId, load]);

  function saveAttempt(value) {
    setAttempt(value);
    remember(attemptKey, value);
  }

  const showResult = useCallback(async (result, signal) => {
    selectOrder(result.id);
    setLastResult(result);
    setWallet((previous) => ({
      ...previous,
      balanceFen: result.status === 'paid' ? null : previous.balanceFen,
      orders: previous.orders.some((item) => item.id === result.id)
        ? previous.orders.map((item) => item.id === result.id ? result : item)
        : [result, ...previous.orders].sort((a, b) => Date.parse(b.createdAt) - Date.parse(a.createdAt)).slice(0, 20),
    }));
    if (result.status === 'paid') setWallet(await customerApi.wallet(signal));
  }, [selectOrder]);

  function create() {
    run('create', async (signal) => {
      const next = attempt?.amountFen === amount ? attempt : { amountFen: amount, requestId: crypto.randomUUID() };
      saveAttempt(next);
      const result = await customerApi.createTopup(next.amountFen, next.requestId, csrfToken, signal);
      saveAttempt(null);
      await showResult(result, signal);
    }, '暂时无法获取付款码。请重试原订单，或刷新余额与记录查看进度。');
  }

  const check = useCallback((id) => run('check', async (signal) => {
    const result = await customerApi.refreshTopup(id, csrfToken, signal);
    await showResult(result, signal);
  }, '暂时无法更新支付结果，请稍后查询。'), [csrfToken, run, showResult]);

  useEffect(() => {
    if (!wallet?.enabled || !pending || !withinPaymentWindow || error) return;
    const poll = () => { if (!document.hidden) check(activeId); };
    const timer = window.setInterval(poll, 10000);
    document.addEventListener('visibilitychange', poll);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener('visibilitychange', poll);
    };
  }, [wallet?.enabled, pending, withinPaymentWindow, error, activeId, check]);

  useEffect(() => {
    if (!pending || !(expiry > Date.now())) return;
    const timer = window.setTimeout(() => updateClock((value) => value + 1), expiry - Date.now());
    return () => window.clearTimeout(timer);
  }, [pending, expiry]);

  return (
    <>
      <section className="panel wallet-panel" aria-label="账户余额与微信充值">
        <div className="wallet-balance">
          <h2>项目余额</h2>
          <p className="wallet-value">{wallet?.balanceFen == null ? '—' : money(wallet.balanceFen)}</p>
          <p className="wallet-terms">充值计入本项目余额，月账单另行结算。</p>
          <button type="button" className="wallet-link" disabled={Boolean(busy)} onClick={() => load(activeId)}>
            刷新余额与记录
          </button>
        </div>
        <div className="wallet-payment">
          {!wallet ? <p role="status">{error ? '余额暂时不可用。' : '正在加载账户余额…'}</p> :
            !wallet.enabled ? <><h2>微信充值</h2><p>微信收款暂未开放。</p></> : order ? (
              <>
                <h2>{pending ? '微信扫码支付' : '充值结果'}</h2>
                <div className="wallet-checkout">
                  {scannable && (
                    <QRCodeSVG value={order.codeUrl} size={176} level="M" marginSize={4} title="微信充值付款码" />
                  )}
                  <div>
                    <strong className="wallet-order-amount">{money(order.amountFen)}</strong>
                    <p role="status">{order.status === 'paid' ? '已到账' : order.status === 'closed' ? '订单已关闭' :
                      scannable ? '使用微信“扫一扫”付款。' : expiry <= Date.now() ? '付款码已过期，请查询支付结果。' :
                      '正在等待付款码，可查询订单获取最新状态。'}</p>
                    {scannable && <p>付款码有效至 {formatDate(order.expiresAt)}</p>}
                    {pending && <button className="button secondary" disabled={Boolean(busy)} onClick={() => check(order.id)}>
                      {busy === 'check' ? '正在查询…' : '查询支付结果'}
                    </button>}
                  </div>
                </div>
                <button className="wallet-link" disabled={Boolean(busy)} onClick={() => selectOrder(null)}>
                  {pending ? '选择其他充值金额' : '继续充值'}
                </button>
              </>
            ) : activeId ? (
              <><h2>微信充值</h2><p role="status">正在核对已选订单，请刷新余额与记录查询。</p></>
            ) : (
              <>
                <h2>微信充值</h2>
                <fieldset className="wallet-options" disabled={Boolean(busy)}>
                  <legend>选择充值金额</legend>
                  {wallet.amountOptionsFen.map((value) => (
                    <label key={value}>
                      <input type="radio" name="topup-amount" value={value} checked={amount === value}
                        onChange={() => { setSelectedAmount(value); saveAttempt(null); setError(''); }} />
                      <span>{value / 100} 元</span>
                    </label>
                  ))}
                </fieldset>
                <button className="button primary" disabled={Boolean(busy) || !amount} onClick={create}>
                  {busy === 'create' ? '正在生成…' : attempt?.amountFen === amount ? '重试原订单' : '生成微信付款码'}
                </button>
              </>
            )}
        </div>
        {error && <p className="message error wallet-error" role="alert">{error}</p>}
      </section>
      {wallet && <section className="panel" aria-labelledby="wallet-history">
        <div className="panel-head"><h2 id="wallet-history">最近充值记录</h2></div>
        {wallet.orders.length === 0 ? <p className="empty">暂无充值记录。</p> : (
          <div className="table-scroll wallet-table" tabIndex={0} role="region" aria-label="最近充值记录">
            <table>
              <thead><tr><th>创建时间（北京时间）</th><th>充值金额</th><th>状态</th><th>订单号</th></tr></thead>
              <tbody>{wallet.orders.map((item) => (
                <tr key={item.id}>
                  <td><time dateTime={item.createdAt}>{formatDate(item.createdAt)}</time></td>
                  <td>{money(item.amountFen)}</td>
                  <td>
                    {item.status === 'pending' && wallet.enabled ? (
                      <button className="wallet-link" disabled={Boolean(busy)} onClick={() => selectOrder(item.id)}>
                        {orderLabel(item)} · 查看
                      </button>
                    ) : <span className={`status ${item.status === 'paid' ? 'positive' : ''}`}>{orderLabel(item)}</span>}
                  </td>
                  <td><code>{item.id}</code></td>
                </tr>
              ))}</tbody>
            </table>
          </div>
        )}
      </section>}
    </>
  );
}
