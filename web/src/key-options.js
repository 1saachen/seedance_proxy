export const keyLifetimes = [
  ['permanent', '长期有效'], ['7', '7 天'], ['30', '30 天'], ['90', '90 天'], ['custom', '自定义'],
];

export function beijingMinute(now) {
  return new Date(now + 8 * 3600_000).toISOString().slice(0, 16);
}

export function keyCreateBody({ name, lifetime, customExpiry, scope, selected }, models, now = Date.now()) {
  const trimmed = name.trim();
  if (!trimmed || trimmed.length > 100) throw new Error('请输入 1 至 100 个字符的 Key 名称。');
  const body = { name: trimmed };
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
