const adminPath = '/api/admin';
const projectPath = (id) => '/projects/' + encodeURIComponent(id);

export class AdminApiError extends Error {
  constructor(status, code) {
    super('Admin API: HTTP ' + status);
    this.status = status;
    this.code = code;
  }
}

async function request(path, { method = 'GET', body, csrfToken, signal } = {}) {
  const headers = { Accept: 'application/json' };
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  if (csrfToken) headers['X-CSRF-Token'] = csrfToken;
  const response = await fetch(adminPath + path, {
    method,
    headers,
    credentials: 'same-origin',
    cache: 'no-store',
    redirect: 'error',
    body: body === undefined ? undefined : JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new AdminApiError(response.status, problem?.detail?.code);
  }
  return response.status === 204 ? null : response.json();
}

function query(path, params, signal) {
  return request(path + '?' + new URLSearchParams(params), { signal });
}

export const adminApi = {
  me: (signal) => request('/me', { signal }),
  login: (body) => request('/login', { method: 'POST', body }),
  logout: (csrfToken) => request('/logout', { method: 'POST', csrfToken }),
  projects: (q, page, signal) => query('/projects', { q, page, pageSize: 15 }, signal),
  createProject: (body, csrfToken) => request('/projects', { method: 'POST', body, csrfToken }),
  updateModelAccess: (id, seedanceEnabled, csrfToken) => request(projectPath(id) + '/model-access', {
    method: 'PUT', body: { seedanceEnabled }, csrfToken,
  }),
  spendControls: (id, signal) => request(projectPath(id) + '/spend-controls', { signal }),
  updateSpendControls: (id, body, csrfToken) => request(projectPath(id) + '/spend-controls', {
    method: 'PATCH', body, csrfToken,
  }),
  keys: (id, signal) => request(projectPath(id) + '/keys', { signal }),
  updateKeyLimits: (projectId, keyId, body, csrfToken) =>
    request(projectPath(projectId) + '/keys/' + encodeURIComponent(keyId) + '/limits', {
      method: 'PUT', body, csrfToken,
    }),
  usage: (id, month, page, signal) => query(projectPath(id) + '/usage', { month, page, pageSize: 25 }, signal),
  statement: (id, month, page, signal) =>
    query(projectPath(id) + '/statements/' + encodeURIComponent(month), { page, pageSize: 50 }, signal),
  confirmStatement: (id, month, expectedPayableAmount, csrfToken) =>
    request(projectPath(id) + '/statements/' + encodeURIComponent(month) + '/confirm', {
      method: 'POST',
      body: { expectedPayableAmount },
      csrfToken,
    }),
  terms: (id, signal) => request(projectPath(id) + '/billing-terms', { signal }),
  createTerms: (id, body, csrfToken) => request(projectPath(id) + '/billing-terms', { method: 'POST', body, csrfToken }),
  prices: (kind, page, signal) => query('/prices', { kind, page, pageSize: 25 }, signal),
  priceCatalog: (signal) => request('/prices/catalog', { signal }),
  createPrice: (body, csrfToken) => request('/prices', { method: 'POST', body, csrfToken }),
  createGeneralPrice: (body, csrfToken) => request('/prices/general', { method: 'POST', body, csrfToken }),
  previewVolcenginePrices: (effectiveAt, { kind, payableBps, upstreamModel }, signal) => {
    const params = { effectiveAt, kind, payableBps };
    if (upstreamModel != null) params.upstreamModel = upstreamModel;
    return query('/prices/volcengine/preview', params, signal);
  },
  applyVolcenginePrices: (body, csrfToken) => request('/prices/volcengine/apply', { method: 'POST', body, csrfToken }),
  audit: (page, signal) => query('/audit', { page, pageSize: 25 }, signal),
};

export function adminErrorMessage(error) {
  switch (error.code) {
    case 'cannot_confirm_open_month':
      return '账期尚未结束。请选择之前的月份。';
    case 'future_month':
      return '该账期尚未开始。';
    case 'statement_amount_changed':
      return '应付金额已经变化，请刷新账单并重新核对。';
    case 'api_key_revoked':
      return '这枚业务 Key 已删除。请刷新用量以查看最新状态。';
    case 'api_key_expired':
      return '这枚业务 Key 已过期。请刷新用量以查看最新状态。';
    case 'invalid_effective_at':
      return '请选择有效的北京时间，精确到秒。';
    case 'official_price_effective_too_early':
      return '生效时间需在官网价核验日期当天或之后。';
    case 'official_price_catalog_incomplete':
      return '当前官网价目录不完整，暂时无法导入。';
    case 'invalid_price_model':
      return '请选择该分类中支持当前计费档位的模型。';
    case 'official_price_out_of_range':
      return '按此比例计算的单价超出支持范围，请降低平台价比例。';
    case 'official_price_preview_stale':
      return '价目已发生变化，请刷新预览后重新核对。';
    case 'price_conflict':
      return '所选时间存在冲突价目，请刷新预览并选择其他生效时间。';
    default:
      break;
  }
  switch (error.status) {
    case 400:
    case 422:
      return '请检查填写的内容后重试。';
    case 403:
      return '当前会话无法执行此操作，请重新加载页面后重试。';
    case 404:
      return '找不到这条记录，请刷新列表。';
    case 409:
      return '此记录与现有数据冲突，请刷新并核对后重试。';
    case 429:
      return '尝试次数过多，请稍后重试。';
    default:
      return '请求暂时无法完成，请稍后重试。';
  }
}
