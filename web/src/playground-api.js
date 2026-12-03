const tasksPath = '/api/v3/contents/generations/tasks';
const taskIdPattern = /^vid_[A-Za-z0-9_-]{1,128}$/;
const groupIdPattern = /^grp_[0-9a-f]{32}$/;
const uploadIdPattern = /^upl_[0-9a-f]{32}$/;
const assetIdPattern = /^ast_[0-9a-f]{32}$/;
const modelIdPattern = /^doubao-seedance-[A-Za-z0-9.-]{1,62}$/;
const legacyVariantResolutions = ['480p', '720p'];
const legacyStandardResolutions = [...legacyVariantResolutions, '1080p'];
const legacyVideoModels = {
  'doubao-seedance-2.5': { maxDuration: 30, resolutions: legacyStandardResolutions, audioOnly: true, allowsOutputFormat: true },
  'doubao-seedance-2.5-flash': { maxDuration: 30, resolutions: legacyVariantResolutions, audioOnly: true, allowsOutputFormat: true },
  'doubao-seedance-2.0': { maxDuration: 15, resolutions: legacyStandardResolutions, audioOnly: false, allowsOutputFormat: false },
  'doubao-seedance-2.0-fast': { maxDuration: 15, resolutions: legacyVariantResolutions, audioOnly: false, allowsOutputFormat: false },
  'doubao-seedance-2.0-mini': { maxDuration: 15, resolutions: legacyVariantResolutions, audioOnly: false, allowsOutputFormat: false },
};
const videoOptionTypes = {
  ratio: 'string', generate_audio: 'boolean', watermark: 'boolean', seed: 'number', output_format: 'string',
  omni_reference_task_type: 'string',
};
const referenceTaskTypes = new Set(['reference', 'edit', 'extend']);

export const mediaKinds = {
  Image: { label: '图片', extensions: ['jpg', 'jpeg', 'png', 'webp', 'gif', 'bmp', 'tif', 'tiff'], mib: 30 },
  Video: { label: '视频', extensions: ['mp4', 'mov'], mib: 200 },
  Audio: { label: '音频', extensions: ['wav', 'mp3'], mib: 15 },
};

export function httpsVideoUrl(value) {
  if (typeof value !== 'string' || !/^https:\/\/[^/@?#]+(?:[/?#]|$)/i.test(value) || /[\s\\]/.test(value)) return null;
  try {
    const url = new URL(value);
    return url.hostname && !url.username && !url.password && !url.hash ? value : null;
  } catch {
    return null;
  }
}

class VideoApiError extends Error {
  constructor(code, status, detail, retryAfter) {
    super('Video API request failed');
    this.code = code;
    this.status = status;
    this.taskId = matchesId(detail?.task_id, taskIdPattern) ? detail.task_id : null;
    this.uploadId = matchesId(detail?.uploadId, uploadIdPattern) ? detail.uploadId : null;
    this.retryAfter = status === 429 && /^[1-9][0-9]?$/.test(retryAfter ?? '') ? Number(retryAfter) : null;
  }
}

async function request(key, path, { body, form, idempotencyKey, signal } = {}) {
  const headers = { Accept: 'application/json', Authorization: `Bearer ${key}` };
  if (body) headers['Content-Type'] = 'application/json';
  if (idempotencyKey) headers['Idempotency-Key'] = idempotencyKey;
  const timer = AbortSignal.timeout(form ? 180_000 : 45_000);
  const requestSignal = signal ? AbortSignal.any([signal, timer]) : timer;
  let response;
  let payload;
  try {
    response = await fetch(path, {
      method: body || form ? 'POST' : 'GET',
      headers,
      credentials: 'omit',
      redirect: 'error',
      cache: 'no-store',
      body: body ? JSON.stringify(body) : form,
      signal: requestSignal,
    });
    payload = await response.json().catch(() => null);
  } catch {
    signal?.throwIfAborted();
    throw new VideoApiError(timer.aborted ? 'timeout' : 'network');
  }
  signal?.throwIfAborted();
  if (timer.aborted) throw new VideoApiError('timeout');
  if (!response.ok) {
    const detail = payload?.detail;
    const code = typeof detail?.code === 'string' ? detail.code : 'request_rejected';
    throw new VideoApiError(code, response.status, detail, response.headers.get('Retry-After'));
  }
  if (!payload || typeof payload !== 'object' || Array.isArray(payload)) throw new VideoApiError('invalid_response');
  return payload;
}

function matchesId(value, pattern) {
  return typeof value === 'string' && value === value.trim() && pattern.test(value);
}

function readId(value, pattern) {
  if (!matchesId(value, pattern)) throw new VideoApiError('invalid_response');
  return value;
}

function readVideoModel(id, video) {
  const legacy = Object.hasOwn(legacyVideoModels, id) ? legacyVideoModels[id] : null;
  if (video === undefined) {
    // Keep conservative limits for aliases advertised by servers without capability metadata.
    if (!legacy) return null;
    return {
      id, ...legacy, resolutions: [...legacy.resolutions], supportsReferenceTaskTypes: legacy.allowsOutputFormat,
      referenceLimits: { Image: 9, Video: 3, Audio: 3 },
    };
  }
  const {
    max_duration: maxDuration, resolutions, audio_only: audioOnly,
    frame_ratio_adaptive: adaptiveFrameRatio = legacy?.allowsOutputFormat ?? false,
  } = video ?? {};
  const referenceLimits = {
    Image: video?.max_reference_images, Video: video?.max_reference_videos, Audio: video?.max_reference_audios,
  };
  if (!Number.isSafeInteger(maxDuration) || maxDuration < 4 || typeof audioOnly !== 'boolean' || typeof adaptiveFrameRatio !== 'boolean' ||
    !Array.isArray(resolutions) || !resolutions.length ||
    !resolutions.every((resolution) => typeof resolution === 'string' && /^(?:[1-9]\d{2,3}p|4k)$/.test(resolution)) ||
    !Object.values(referenceLimits).every((limit) => Number.isSafeInteger(limit) && limit >= 0)) {
    throw new VideoApiError('invalid_response');
  }
  return {
    id, maxDuration, resolutions: [...new Set(resolutions)], audioOnly,
    allowsOutputFormat: adaptiveFrameRatio, supportsReferenceTaskTypes: adaptiveFrameRatio, referenceLimits,
  };
}

export async function listVideoModels(key, signal) {
  const result = await request(key, '/v1/models', { signal });
  if (!Array.isArray(result.data)) throw new VideoApiError('invalid_response');
  const models = new Map();
  for (const item of result.data) {
    if (!matchesId(item?.id, modelIdPattern) || models.has(item.id)) continue;
    const model = readVideoModel(item.id, item.video);
    if (model) models.set(item.id, model);
  }
  return [...models.values()];
}

export const previewVideoModels = Object.keys(legacyVideoModels).map((id) => readVideoModel(id));

export async function getVideoTask(key, id, signal) {
  readId(id, taskIdPattern);
  const result = await request(key, `${tasksPath}/${encodeURIComponent(id)}`, { signal });
  if (result.id !== id || typeof result.status !== 'string') throw new VideoApiError('invalid_response');
  return result;
}

export function createVideoRun({ model, prompt, duration, resolution, media, options }) {
  const requestId = crypto.randomUUID();
  const requestOptions = {};
  for (const [field, type] of Object.entries(videoOptionTypes)) {
    if (!options || !Object.hasOwn(options, field)) continue;
    const value = options[field];
    if (typeof value !== type || (field === 'seed' && !Number.isSafeInteger(value))) continue;
    if (field === 'omni_reference_task_type' && !referenceTaskTypes.has(value)) continue;
    requestOptions[field] = value;
  }
  return {
    model, prompt, duration, resolution, requestId,
    options: Object.freeze(requestOptions),
    groupName: `视频体验 ${requestId}`,
    media: media.map(({ id, file, kind, reference }) => ({
      id, file, kind, uploadKey: crypto.randomUUID(),
      ...(/^asset:\/\/ast_[0-9a-f]{32}$/.test(reference ?? '') && { reference }),
    })),
  };
}

export function waitForPoll(interval, signal) {
  signal.throwIfAborted();
  return new Promise((resolve, reject) => {
    function onAbort() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    const timer = setTimeout(() => {
      signal.removeEventListener('abort', onAbort);
      resolve();
    }, interval);
    signal.addEventListener('abort', onAbort, { once: true });
  });
}

async function getOrCreateGroup(key, run, signal) {
  // Group creation has no idempotency key. Check the unique local name before replaying a lost response.
  if (run.groupUnconfirmed) {
    const { groups } = await request(key, '/api/asset-group/list?pageNumber=1&pageSize=100', { signal });
    if (!Array.isArray(groups)) throw new VideoApiError('invalid_response');
    const match = groups.find((group) => group?.name === run.groupName);
    if (match) return readId(match.id, groupIdPattern);
  }
  run.groupUnconfirmed = true;
  try {
    const result = await request(key, '/api/asset-group/create', { body: { name: run.groupName }, signal });
    return readId(result.group?.id, groupIdPattern);
  } catch (error) {
    if (error.code === 'key_rpm_exceeded') run.groupUnconfirmed = false;
    throw error;
  }
}

async function stageUpload(key, item, signal) {
  if (item.uploadReady) return;
  if (item.uploadId) {
    const existing = await request(key, `/api/asset/upload-file/${item.uploadId}`, { signal });
    if (existing.uploadId !== item.uploadId) throw new VideoApiError('invalid_response');
    if (existing.status === 'staged') {
      item.uploadReady = true;
      return;
    }
    if (existing.status !== 'failed') {
      throw new VideoApiError(existing.status === 'expired' ? 'upload_expired' : 'upload_in_progress');
    }
  }
  const form = new FormData();
  form.append('assetType', item.kind);
  form.append('file', item.file, item.file.name);
  try {
    const result = await request(key, '/api/asset/upload-file', { form, idempotencyKey: item.uploadKey, signal });
    item.uploadId = readId(result.uploadId, uploadIdPattern);
    item.uploadReady = true;
  } catch (error) {
    if (error.uploadId) item.uploadId = error.uploadId;
    throw error;
  }
}

async function waitForAsset(key, assetId, signal) {
  const end = Date.now() + 120_000;
  while (Date.now() < end) {
    const { asset } = await request(key, `/api/asset/get?${new URLSearchParams({ assetId })}`, { signal });
    if (asset?.id !== assetId) throw new VideoApiError('invalid_response');
    if (asset.status === 'Active' && asset.reference === `asset://${assetId}`) return asset.reference;
    if (asset.status === 'Failed') throw new VideoApiError('asset_processing_failed');
    if (asset.status !== 'Processing') throw new VideoApiError('invalid_response');
    await waitForPoll(2_000, signal);
  }
  throw new VideoApiError('asset_timeout');
}

export function videoRequestBody(run, { preview = false } = {}) {
  const content = [{ type: 'text', text: run.prompt }];
  for (const [index, item] of run.media.entries()) {
    const kind = item.kind.toLowerCase();
    const field = `${kind}_url`;
    const reference = item.reference || (preview && `asset://<${item.kind.toUpperCase()}_ASSET_ID_${index + 1}>`);
    if (!reference) throw new VideoApiError('asset_not_active');
    content.push({ type: field, [field]: { url: reference }, role: `reference_${kind}` });
  }
  return { model: run.model, content, duration: run.duration, resolution: run.resolution, ...run.options };
}

export async function submitVideoRun(key, run, signal, onStep, onAssetReady) {
  if (run.taskId) return run.taskId;
  signal.throwIfAborted();
  if (run.media.some((item) => !item.reference) && !run.groupId) {
    onStep('group');
    run.groupId = await getOrCreateGroup(key, run, signal);
  }
  for (const [index, item] of run.media.entries()) {
    if (item.reference) continue;
    if (!item.assetId) {
      onStep('upload', index + 1, run.media.length);
      await stageUpload(key, item, signal);
      onStep('register', index + 1, run.media.length);
      const { asset } = await request(key, '/api/asset/create', {
        body: { groupId: run.groupId, uploadId: item.uploadId, assetType: item.kind, name: `视频参考 ${index + 1}` },
        signal,
      });
      item.assetId = readId(asset?.id, assetIdPattern);
    }
    onStep('asset', index + 1, run.media.length);
    item.reference = await waitForAsset(key, item.assetId, signal);
    onAssetReady?.(item.id, item.reference);
  }
  const body = videoRequestBody(run);
  onStep('submit');
  signal.throwIfAborted();
  const wasUncertain = run.submissionUncertain;
  run.submissionUncertain = true;
  try {
    const result = await request(key, tasksPath, { body, idempotencyKey: run.requestId, signal });
    run.taskId = readId(result.id, taskIdPattern);
    run.submissionUncertain = false;
    return run.taskId;
  } catch (error) {
    if (error.taskId) run.taskId = error.taskId;
    const rejectedBeforeSubmission = error.code === 'provider_unavailable' || error.code === 'project_budget_estimate_unavailable' ||
      [400, 401, 403, 404, 422, 429].includes(error.status);
    if (error.code === 'video_submission_failed' || (!wasUncertain && !run.taskId && rejectedBeforeSubmission)) {
      run.submissionUncertain = false;
    }
    throw error;
  }
}
