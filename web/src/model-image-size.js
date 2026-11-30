const dimensionPattern = /^([1-9][0-9]{0,5})x([1-9][0-9]{0,5})$/;
const maxPixelsByModel = new Map([
  ['doubao-seedream-5.5', 8_294_400],
  ['doubao-seedream-5.0-pro', 4_624_220],
]);
const pixelsFormat = new Intl.NumberFormat('zh-CN');

export function imageSizeLimits(model) {
  const maxPixels = maxPixelsByModel.get(model);
  return maxPixels === undefined ? null : { minPixels: 921_600, maxPixels, maxAspectRatio: 16 };
}

export function customImageSizeError(value, model) {
  const dimensions = typeof value === 'string' ? dimensionPattern.exec(value) : null;
  if (!dimensions || dimensions[0] !== value) return '请输入宽x高，例如 1280x720，长宽均为 1 至 6 位正整数。';

  const limits = imageSizeLimits(model);
  if (!limits) return '';

  const width = Number(dimensions[1]);
  const height = Number(dimensions[2]);
  const pixels = width * height;
  const { minPixels, maxPixels, maxAspectRatio } = limits;
  if (pixels < minPixels || pixels > maxPixels) {
    return '总像素数须在 ' + pixelsFormat.format(minPixels) + ' 至 ' + pixelsFormat.format(maxPixels) + ' 之间。';
  }
  if (Math.max(width, height) > maxAspectRatio * Math.min(width, height)) {
    return '最长边与最短边的比值不得超过 ' + maxAspectRatio + ':1。';
  }
  return '';
}
