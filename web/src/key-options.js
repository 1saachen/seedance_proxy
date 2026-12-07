export const keyCreationNotice = '完整密钥只在创建成功时显示一次，请立即复制并保存在服务端。';

export const keyLifetimes = [
  ['permanent', '长期有效'], ['7', '7 天'], ['30', '30 天'], ['90', '90 天'], ['custom', '自定义'],
];

export function beijingMinute(now) {
  return new Date(now + 8 * 3600_000).toISOString().slice(0, 16);
}

export function keyAccessFields({ name, limitIp = false, ipText = '' }) {
  const trimmed = name.trim();
  if (!trimmed || trimmed.length > 100) throw new Error('请输入 1 至 100 个字符的 Key 名称。');
  const addresses = limitIp ? [...new Set(ipText.trim().split(/[\s,，;；]+/).filter(Boolean))] : [];
  if (limitIp && !addresses.length) throw new Error('请至少填写一个允许的 IP 地址或 CIDR 网段。');
  if (addresses.length > 256) throw new Error('每枚 Key 最多可设置 256 条 IP 白名单。');
  return { name: trimmed, ipAllowlist: addresses };
}

export function keyUpdateBody(form, key) {
  const { name, ipAllowlist } = keyAccessFields(form);
  const body = {};
  if (name !== key.name) body.name = name;
  if (JSON.stringify(ipAllowlist) !== JSON.stringify(key.ipAllowlist || [])) body.ipAllowlist = ipAllowlist;
  return body;
}

export function keyCreateBody(form, models, now = Date.now()) {
  const { lifetime, customExpiry, scope, selected } = form;
  const { name, ipAllowlist } = keyAccessFields(form);
  const body = ipAllowlist.length ? { name, ipAllowlist } : { name };
  if (lifetime === 'custom') {
    const stamp = customExpiry + ':00+08:00';
    const time = Date.parse(stamp);
    if (!Number.isFinite(time) || beijingMinute(time) !== customExpiry || time <= now) {
      throw new Error('请选择晚于当前时间的到期时间（北京时间）。');
    }
    body.expiresAt = stamp;
  } else if (lifetime !== 'permanent') {
    if (!['7', '30', '90'].includes(lifetime)) throw new Error('请选择有效期。');
    body.expiresInDays = Number(lifetime);
  }
  if (scope === 'selected') {
    const available = new Set(models?.map((m) => m.id));
    if (!models || !selected.length || selected.some((id) => !available.has(id))) {
      throw new Error('请至少选择一个当前项目可用的模型。');
    }
    body.allowedModels = [...new Set(selected)];
  } else if (scope !== 'all') throw new Error('请选择可用模型范围。');
  return body;
}
