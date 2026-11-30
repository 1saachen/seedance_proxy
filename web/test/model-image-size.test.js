import assert from 'node:assert/strict';
import test from 'node:test';
import { customImageSizeError, imageSizeLimits } from '../src/model-image-size.js';

const seedream55 = 'doubao-seedream-5.5';
const seedream50Pro = 'doubao-seedream-5.0-pro';

test('validates dimensions as positive ASCII integers separated by lowercase x', () => {
  for (const invalid of ['', null, '1K', '1280X720', '1280×720', '1280x 720', '1280x720\n',
    '1280x720.0', '01280x720', '1280x0', '1280x1000000']) {
    assert.match(customImageSizeError(invalid, seedream55), /宽x高/);
  }
});

test('enforces each model pixel range at both inclusive boundaries', () => {
  assert.deepEqual(imageSizeLimits(seedream55), { minPixels: 921_600, maxPixels: 8_294_400, maxAspectRatio: 16 });
  assert.deepEqual(imageSizeLimits(seedream50Pro), { minPixels: 921_600, maxPixels: 4_624_220, maxAspectRatio: 16 });
  assert.equal(customImageSizeError('1280x720', seedream55), '');
  assert.equal(customImageSizeError('720x1280', seedream50Pro), '');
  assert.equal(customImageSizeError('3840x2160', seedream55), '');
  assert.equal(customImageSizeError('2830x1634', seedream50Pro), '');
  assert.match(customImageSizeError('1279x720', seedream55), /921,600/);
  assert.match(customImageSizeError('3840x2161', seedream55), /8,294,400/);
  assert.match(customImageSizeError('2831x1634', seedream50Pro), /4,624,220/);
});

test('enforces image aspect ratio in either orientation for known models', () => {
  assert.equal(customImageSizeError('3840x240', seedream55), '');
  assert.equal(customImageSizeError('240x3840', seedream50Pro), '');
  assert.match(customImageSizeError('3841x240', seedream55), /16:1/);
  assert.match(customImageSizeError('240x3841', seedream50Pro), /16:1/);
});

test('checks format without inventing pixel or aspect limits for unknown models', () => {
  const unknownModel = 'unlisted-image-model';
  assert.equal(imageSizeLimits(unknownModel), null);
  assert.equal(customImageSizeError('1x1', unknownModel), '');
  assert.equal(customImageSizeError('999999x1', unknownModel), '');
  assert.match(customImageSizeError('1X1', unknownModel), /宽x高/);
});
