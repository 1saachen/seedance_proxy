import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  buildModelApiExample, currentModelCommand, modelRequestDraft, MODEL_EXPERIENCE_CONTENT, MODEL_EXPERIENCE_PREVIEW_MODELS,
} from '../src/model-experience-content.js';
import { createVideoRun, submitVideoRun, videoRequestBody } from '../src/playground-api.js';

test('copyable samples match each model API and include retry keys for image and video', () => {
  const samples = {
    text: ['/v1/chat/completions', 'doubao-seed-2.1-pro'],
    image: ['/v1/images/generations', 'doubao-seedream-5.0-pro'],
    video: ['/api/v3/contents/generations/tasks', 'doubao-seedance-2.0-fast'],
  };
  for (const [mode, [endpoint, model]] of Object.entries(samples)) {
    const command = buildModelApiExample(mode, { model });
    assert.ok(command.includes(`"$BASE_URL${endpoint}"`));
    assert.ok(command.includes('Authorization: Bearer $API_KEY'));
    assert.equal(command.includes('Idempotency-Key: $IDEMPOTENCY_KEY'), mode !== 'text');

    const body = JSON.parse(command.split("<<'JSON'\n")[1].split('\nJSON')[0]);
    const [{ prompt }] = MODEL_EXPERIENCE_CONTENT[mode].examples;
    assert.equal(body.model, model);
    if (mode === 'text') assert.deepEqual(body.messages, [{ role: 'user', content: prompt }]);
    if (mode === 'image') assert.equal(body.prompt, prompt);
    if (mode === 'video') assert.deepEqual(body.content, [{ type: 'text', text: prompt }]);
  }
});

function copiedBody(mode, body) {
  return JSON.parse(currentModelCommand(mode, body).command.split("<<'JSON'\n")[1].split('\nJSON')[0]);
}

test('selecting GLM keeps thinking on in both the submitted and copied request', () => {
  const model = 'glm-5.4';
  assert.deepEqual(MODEL_EXPERIENCE_PREVIEW_MODELS.find((item) => item.id === model), { id: model, type: 'text' });
  const settings = { maxTokens: '128', thinking: 'disabled' };
  const draft = (id) => modelRequestDraft('text', { model: id, prompt: '解释递归', textSettings: settings }).body;
  const body = draft(model);
  assert.deepEqual(body, { model, messages: [{ role: 'user', content: '解释递归' }], max_tokens: 128, thinking: { type: 'enabled' } });
  assert.deepEqual(copiedBody('text', body), body);
  assert.equal(draft('doubao-seed-2.1-lite').thinking.type, 'disabled');
});

test('current commands preserve prompt text and the same typed values as the model request', () => {
  const prompt = "保留换行\nJSON\n和引号 '\"。";
  const { body } = modelRequestDraft('text', {
    model: 'text-test', prompt,
    textSettings: { maxTokens: '12', temperature: '0', topP: '0.75', thinking: 'disabled' },
  });
  assert.deepEqual(copiedBody('text', body), {
    model: 'text-test', messages: [{ role: 'user', content: prompt }],
    max_tokens: 12, temperature: 0, top_p: 0.75, thinking: { type: 'disabled' },
  });
  const { body: image } = modelRequestDraft('image', {
    model: 'doubao-seedream-5.5', prompt, imageSettings: {
      imageUrl: 'https://example.test/t.png', size: 'custom', customSize: '1024x1024', watermark: 'false', outputFormat: 'jpeg',
    },
  });
  assert.deepEqual(copiedBody('image', image), {
    model: 'doubao-seedream-5.5', prompt, image: 'https://example.test/t.png',
    size: '1024x1024', output_format: 'jpeg', watermark: false,
  });
  const signed = { ...image, image: 'https://example.test/t.png?signature=synthetic' };
  const exported = currentModelCommand('image', signed);
  assert.ok(exported.note.includes('参考图地址'));
  assert.equal(copiedBody('image', signed).image, signed.image);
  assert.equal(currentModelCommand('image', modelRequestDraft('image', {
    model: 'doubao-seedream-5.5', prompt, imageSettings: { size: 'custom', customSize: '1x1' },
  }).body), null);
});

test('video commands use placeholders until registration, then use the same project asset as submission', async (t) => {
  const draft = {
    model: 'doubao-seedance-2.5', prompt: '转身', duration: 4, resolution: '720p',
    media: [{ file: new File(['fixture'], 'private-fixture.png'), kind: 'Image' }],
    options: { ratio: '4:3', generate_audio: false, watermark: false },
  };
  const pending = videoRequestBody(draft, { preview: true });
  const { command, note } = currentModelCommand('video', pending);
  assert.ok(note.includes('Active'));
  assert.ok(!command.includes('private-fixture'));
  assert.equal(copiedBody('video', pending).content[1].image_url.url, 'asset://<IMAGE_ASSET_ID_1>');
  draft.media[0].reference = 'asset://ast_' + 'a'.repeat(32);
  const ready = videoRequestBody(draft, { preview: true });
  assert.equal(currentModelCommand('video', ready).note, '');
  const run = createVideoRun(draft);
  const request = t.mock.method(globalThis, 'fetch', async (path, options) => {
    assert.equal(path, '/api/v3/contents/generations/tasks');
    assert.deepEqual(JSON.parse(options.body), copiedBody('video', ready));
    return Response.json({ id: 'vid_' + 'b'.repeat(32) });
  });
  await submitVideoRun('fixture-only', run, new AbortController().signal, () => {});
  assert.equal(request.mock.callCount(), 1);
});
