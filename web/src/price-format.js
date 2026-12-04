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

export function formatUnitPrice(value) {
  if (value == null) return '未设置';
  return '¥' + String(value).replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1');
}
