import assert from 'node:assert/strict';
import { test } from 'node:test';
import { buildModelApiExample, MODEL_EXPERIENCE_CONTENT } from '../src/model-experience-content.js';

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
