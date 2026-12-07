const customerPath = '/api/customer';

export class ApiError extends Error {
  constructor(status, code) {
    super(`Customer API: HTTP ${status}`);
    this.status = status;
    this.code = code;
  }
}

async function request(path, { method = 'GET', body, csrfToken, bearerKey, signal, csv = false } = {}) {
  const headers = { Accept: csv ? 'text/csv' : 'application/json' };
  if (body) headers['Content-Type'] = 'application/json';
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  if (bearerKey) headers.Authorization = `Bearer ${bearerKey}`;
  const response = await fetch(`${customerPath}${path}`, {
    method,
    headers,
    credentials: 'same-origin',
    cache: 'no-store',
    ...(bearerKey ? { redirect: 'error' } : {}),
    body: body ? JSON.stringify(body) : undefined,
    signal,
  });
  if (!response.ok) {
    const keyRequest = path === '/playground/key' || path === '/keys' || path.startsWith('/keys/');
    const detail = keyRequest ? (await response.json().catch(() => null))?.detail : null;
    throw new ApiError(response.status, typeof detail?.code === 'string' ? detail.code : undefined);
  }
  if (response.status === 204) return null;
  return csv ? response.blob() : response.json();
}

function usageReportFilters({ keyId, model, from, to }) {
  const query = new URLSearchParams();
  for (const [name, value] of Object.entries({ keyId, model, from, to })) {
    if (value) query.set(name, value);
  }
  return query;
}

export const customerApi = {
  me: (signal) => request('/me', { signal }),
  login: (body) => request('/login', { method: 'POST', body }),
  register: (body) => request('/register', { method: 'POST', body }),
  logout: (csrfToken) => request('/logout', { method: 'POST', csrfToken }),
  keys: (signal) => request('/keys', { signal }),
  keyModels: (signal) => request('/key-models', { signal }),
  createKey: (options, csrfToken, signal) =>
    request('/keys', { method: 'POST', body: typeof options === 'string' ? { name: options } : options, csrfToken, signal }),
  createTemporaryKey: (name, expiresInSeconds, csrfToken, signal) =>
    request('/keys/temporary', { method: 'POST', body: { name, expiresInSeconds, autoName: true }, csrfToken, signal }),
  updateKey: (id, options, csrfToken, signal) =>
    request(`/keys/${encodeURIComponent(id)}`, { method: 'PATCH', body: options, csrfToken, signal }),
  deleteKey: (id, csrfToken) => request(`/keys/${encodeURIComponent(id)}`, { method: 'DELETE', csrfToken }),
  verifyPlaygroundKey: (key, signal) => request('/playground/key', { bearerKey: key, signal }),
  prices: (signal) => request('/prices', { signal }),
  priceEstimate: (body, csrfToken, signal) => request('/price-estimate', { method: 'POST', body, csrfToken, signal }),
  callCharge: (id, signal) => request(`/usage/calls/${encodeURIComponent(id)}/charge`, { signal }),
  tasks: ({ taskId, fromDate, toDate, status, page = 1, pageSize = 20 } = {}, signal) => {
    const query = new URLSearchParams({ page, pageSize });
    for (const [name, value] of Object.entries({ taskId, fromDate, toDate, status })) {
      if (value) query.set(name, value);
    }
    return request(`/tasks?${query}`, { signal });
  },
  usage: (month, signal, { day, page, pageSize, includeTrend } = {}) => {
    const query = new URLSearchParams({ month });
    for (const [name, value] of Object.entries({ day, page, pageSize, includeTrend })) {
      if (value != null) query.set(name, value);
    }
    return request(`/usage?${query}`, { signal });
  },
  modelUsage: (month, signal) => request(`/model-usage?${new URLSearchParams({ month })}`, { signal }),
  usageReport: (filters, page, signal) => {
    const query = usageReportFilters(filters);
    query.set('page', page);
    query.set('pageSize', '50');
    return request(`/usage/report?${query}`, { signal });
  },
  usageReportCsv: (filters, signal) => request(`/usage/report.csv?${usageReportFilters(filters)}`, { signal, csv: true }),
  wallet: (signal) => request('/wallet', { signal }),
  createTopup: (amountFen, requestId, csrfToken, signal) =>
    request('/wallet/topups', { method: 'POST', body: { amountFen, requestId }, csrfToken, signal }),
  refreshTopup: (id, csrfToken, signal) =>
    request(`/wallet/topups/${encodeURIComponent(id)}/refresh`, { method: 'POST', csrfToken, signal }),
  billing: (month, page, signal) => request(`/billing?${new URLSearchParams({ month, page, pageSize: 50 })}`, { signal }),
  billingExportUrl: (id) =>
    typeof id === 'string' && /^stmt_[0-9a-f]{32}$/.test(id) ? `${customerPath}/billing/${id}/export.csv` : null,
};

export function projectSpendErrorMessage(code) {
  switch (code) {
    case 'project_inference_paused':
      return '项目已停用新推理，请联系项目管理员。';
    case 'project_budget_exceeded':
      return '项目本月剩余额度不足，无法受理本次推理。';
    case 'project_budget_estimate_unavailable':
      return '暂时无法估算推理费用，请联系项目管理员。';
    default:
      return null;
  }
}

export function requestErrorMessage(error) {
  switch (error.status) {
    case 400:
    case 422:
      return '请求参数有误，请检查后重试。';
    case 403:
      return '当前会话无法执行此操作。请刷新页面后重试。';
    case 409:
      return '当前记录发生冲突，请刷新确认状态后重试。';
    case 429:
      return '尝试次数过多，请稍后重试。';
    default:
      return '暂时无法连接服务，请稍后重试。';
  }
}
