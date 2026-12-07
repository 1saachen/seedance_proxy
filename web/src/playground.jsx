import { useCallback, useEffect, useRef, useState } from 'react';
import { customerApi, projectSpendErrorMessage, requestErrorMessage } from './api.js';
import { ExperienceKeyOptions, businessKeyPattern, readTemporaryExperienceKey } from './experience-key.jsx';
import { KeyReveal } from './key-reveal.jsx';
import { CopyCurrentRequest, ExperienceFrame } from './model-experience.jsx';
import { currentModelCommand } from './model-experience-content.js';
import { CallCharge, PriceEstimate } from './experience-pricing.jsx';
import {
  createVideoRun, getVideoTask, httpsVideoUrl, listVideoModels, mediaKinds, previewVideoModels, submitVideoRun, videoRequestBody, waitForPoll,
} from './playground-api.js';
import { formatDate, formatNumber, Status } from './workbench-format.jsx';
import './playground.css';

const ratios = ['16:9', '4:3', '1:1', '3:4', '9:16', '21:9', 'adaptive'];
const selectableFiles = Object.values(mediaKinds).flatMap(({ extensions }) => extensions.map((ext) => `.${ext}`)).join(',');
const modelLabels = {
  'doubao-seedance-2.5': 'Seedance 2.5',
  'doubao-seedance-2.5-flash': 'Seedance 2.5 Flash',
  'doubao-seedance-2.0': 'Seedance 2.0',
  'doubao-seedance-2.0-fast': 'Seedance 2.0 Fast',
  'doubao-seedance-2.0-mini': 'Seedance 2.0 Mini',
};
const stepNames = {
  group: '正在创建素材组', upload: '正在上传参考素材', register: '正在登记参考素材',
  asset: '正在等待参考素材可用', submit: '正在提交视频任务',
};
const pendingStates = new Set(['queued', 'running', 'submitting']);
const terminalStates = new Set(['succeeded', 'failed', 'cancelled', 'canceled', 'expired', 'submission_failed']);
const stateNotes = {
  queued: '任务已进入队列。',
  running: 'Seedance 正在生成视频。',
  submitting: '服务端正在确认提交。',
  failed: 'Seedance 未能生成视频。',
  cancelled: '任务已取消。',
  canceled: '任务已取消。',
  expired: '任务已过期。',
  submission_failed: 'Seedance 未接受该请求。',
  submission_unknown: '提交结果待确认，可用原业务 Key 查询该任务。',
};

const failureMessages = {
  asset_not_active: '参考素材暂不可用。',
  asset_processing_failed: '参考素材处理失败，请更换文件。',
  asset_provider_rejected: '素材服务拒绝了该请求，请检查参考文件。',
  asset_provider_unavailable: '素材服务暂不可用，请稍后继续。',
  asset_submission_unknown: '素材服务尚未确认登记，请稍后继续核对。',
  asset_timeout: '参考素材仍在处理中，可继续查询。',
  key_concurrency_exceeded: '当前业务 Key 已达到共享并发上限，请等已有生成结束后继续。',
  key_rpm_exceeded: '当前业务 Key 请求过于频繁，请稍后继续。',
  provider_unavailable: '视频服务暂不可用，请稍后继续。',
  upload_expired: '文件暂存已过期，请重新开始并上传。',
  upload_in_progress: '文件暂存仍在处理中，请稍后继续。',
  upload_registration_pending: '素材的登记结果尚未确认，请稍后继续核对。',
  upload_registration_unavailable: '服务端暂未启用本地参考素材登记。',
  upload_storage_failed: '文件暂存尚未完成，请稍后继续核对。',
  video_daily_limit: '当前项目已达到今日提交上限，请稍后继续。',
  video_status_unavailable: '视频状态暂不可查询，请稍后刷新。',
  timeout: '请求超时，请稍后继续。',
};

function businessError(error) {
  if (error.code === 'key_ip_forbidden') return '当前来源 IP 不在白名单内，可在「API 接入」的 Key 设置中检查。';
  if (error.code === 'key_model_forbidden') return '此 Key 未获准使用该视频模型，请在「API 接入」查看可用模型。';
  const spendMessage = projectSpendErrorMessage(error.code);
  if (spendMessage) return spendMessage;
  if (error.code === 'key_rpm_exceeded' && error.retryAfter) {
    return `当前业务 Key 已达到每分钟请求上限，请在 ${error.retryAfter} 秒后继续。`;
  }
  if (Object.hasOwn(failureMessages, error.code)) return failureMessages[error.code];
  switch (error.status) {
    case 401: return '业务 Key 已失效，请连接本项目的有效 Key。';
    case 403: return '当前业务 Key 无法执行此操作。';
    case 404: return '该记录不可访问，请核对业务 Key。';
    case 413: return '参考文件超过大小限制。';
    case 415: return '素材格式或实际内容与所选类型不符。';
    case 400:
    case 422: return '请检查生成参数和参考素材。';
    default: return '暂时无法完成此次请求，请稍后继续。';
  }
}

async function keyFingerprint(key) {
  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(key));
  return Array.from(new Uint8Array(digest)).join(',');
}

function useVideoModels(active, videoKey) {
  const [snapshot, setSnapshot] = useState(null);
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    if (!active || !videoKey) {
      setSnapshot(null);
      return;
    }
    const controller = new AbortController();
    listVideoModels(videoKey, controller.signal).then(
      (models) => {
        if (!controller.signal.aborted) setSnapshot({ key: videoKey, revision, models });
      },
      (error) => {
        if (!controller.signal.aborted) setSnapshot({ key: videoKey, revision, error });
      },
    );
    return () => controller.abort();
  }, [active, videoKey, revision]);
  const current = snapshot?.key === videoKey && snapshot.revision === revision ? snapshot : null;
  return { ...current, reload: () => setRevision((value) => value + 1) };
}

function VideoKey({ active, csrfToken, onExpired, videoKey, expiresAt, onKeyChange, onKeysChanged, working, connectionError }) {
  const [draft, setDraft] = useState(null);
  const [issued, setIssued] = useState(null);
  const [activity, setActivity] = useState('');
  const [error, setError] = useState('');
  const operation = useRef(null);
  const input = useRef(null);
  const verifiedControl = useRef(null);
  const focusNext = useRef(null);
  const previousKey = useRef(videoKey);

  useEffect(() => () => operation.current?.abort(), [active]);
  useEffect(() => {
    if (!videoKey && previousKey.current) setIssued(null);
    previousKey.current = videoKey;
    if (!active) return;
    if (videoKey && focusNext.current === 'verified') verifiedControl.current?.focus();
    if (!videoKey && focusNext.current === 'entry') input.current?.focus();
    focusNext.current = null;
  }, [active, videoKey]);

  async function connect(lifetime) {
    if (!active || operation.current || working) return;
    const create = lifetime !== undefined;
    let secret = draft?.secret.trim() ?? '';
    let expiry = draft?.expiresAt;
    if (!create && !businessKeyPattern.test(secret)) {
      setError('请输入完整的业务 API Key。');
      input.current?.focus();
      return;
    }
    const controller = new AbortController();
    let verifying = !create;
    operation.current = controller;
    setActivity(create ? 'create' : 'connect');
    setError('');
    try {
      if (create) {
        const result = await customerApi.createTemporaryKey('视频体验', lifetime, csrfToken, controller.signal);
        onKeysChanged();
        controller.signal.throwIfAborted();
        const temporary = readTemporaryExperienceKey(result);
        if (!temporary) {
          setError('暂时无法验证临时 Key 的有效期，请稍后重试。');
          return;
        }
        ({ secret, expiresAt: expiry } = temporary);
        setDraft(temporary);
        setIssued(temporary);
      }
      verifying = true;
      await customerApi.verifyPlaygroundKey(secret, controller.signal);
      controller.signal.throwIfAborted();
      if (!create && !issued) focusNext.current = 'verified';
      onKeyChange(secret, expiry);
      setDraft(null);
    } catch (caught) {
      if (controller.signal.aborted) return;
      if (caught.status === 401) onExpired(true);
      else if (caught.code === 'key_ip_forbidden') setError(businessError(caught));
      else if (caught.status === 403 && verifying) setError('请在「API 接入」确认使用的是本项目仍然有效的 Key。');
      else setError(requestErrorMessage(caught));
    } finally {
      if (operation.current === controller) {
        operation.current = null;
        setActivity('');
      }
    }
  }

  return (
    <section className="panel playground-key" aria-labelledby="playground-key-heading">
      <div>
        <h2 id="playground-key-heading">业务 API Key</h2>
      </div>
      {videoKey ? (
        <div className="playground-key-connected">
          <div>
            <p>已连接本项目的业务 Key。</p>
            {expiresAt && <p>到期时间：{formatDate(expiresAt)}（北京时间）。请在到期前查询并下载视频。</p>}
          </div>
          <button ref={verifiedControl} type="button" className="button secondary" disabled={working} onClick={() => {
            setIssued(null);
            setError('');
            focusNext.current = 'entry';
            onKeyChange('');
          }}>更换 Key</button>
        </div>
      ) : (
        <ExperienceKeyOptions draft={draft?.secret ?? ''} inputRef={input} activity={activity} createDisabled={Boolean(issued)}
          existingHelp={<>连接本项目的 Key。需要长期查询视频时，可在 <a href="#api">API 接入</a> 创建长期 Key。</>}
          temporaryHelp="到期后无法用这枚 Key 查询结果，请在到期前下载视频。"
          onDraftChange={(secret) => { setDraft({ secret }); setError(''); }}
          onConnect={() => void connect()} onCreate={(lifetime) => void connect(lifetime)} />
      )}
      {issued && <KeyReveal secret={issued.secret} expiresAt={issued.expiresAt} onClose={() => setIssued(null)} />}
      {(error || connectionError) && <p className="message error" role="alert">{error || connectionError}</p>}
    </section>
  );
}

function getMediaProblem(model, media) {
  if (!model || !media.length) return '';
  for (const [kind, limit] of Object.entries(model.referenceLimits)) {
    if (media.filter((item) => item.kind === kind).length > limit) {
      return `当前模型最多支持 ${limit} 个参考${mediaKinds[kind].label}，请移除多余的文件。`;
    }
  }
  if (!model.audioOnly && media.every(({ kind }) => kind === 'Audio')) {
    return '当前模型使用参考音频时，还需要添加参考图片或视频。';
  }
  return '';
}

function chooseResolution(resolutions, preferred) {
  return [preferred, '720p'].find((item) => resolutions.includes(item)) ?? resolutions[0] ?? '';
}

function ReferenceFiles({ selected, setSelected, referenceLimits, mediaProblem }) {
  const [error, setError] = useState('');

  function addFiles(event) {
    const next = [...selected];
    let problem = '';
    for (const file of event.target.files) {
      const extension = file.name.split('.').pop().toLowerCase();
      const match = Object.entries(mediaKinds).find(([, format]) => format.extensions.includes(extension));
      if (!match) {
        problem ||= `暂不支持「${file.name}」的文件格式。`;
        continue;
      }
      const [kind, format] = match;
      const limit = referenceLimits[kind];
      if (next.filter((item) => item.kind === kind).length >= limit) {
        problem ||= `${format.label}最多可添加 ${limit} 个。`;
        continue;
      }
      if (!file.size || file.size > format.mib * 1024 * 1024) {
        problem ||= `${format.label}文件需大于 0，且最多 ${format.mib} MiB。`;
        continue;
      }
      next.push({ file, kind, id: crypto.randomUUID() });
    }
    setSelected(next);
    setError(problem);
    event.target.value = '';
  }

  return (
    <div className="playground-reference">
      <details className="experience-advanced">
        <summary>
          <span>参考素材</span>
          <small>{selected.length ? `已选 ${selected.length} 个参考文件` : '可选'}</small>
        </summary>
        <div className="playground-field">
          <label htmlFor="playground-media">添加参考素材</label>
          <input id="playground-media" type="file" accept={selectableFiles} multiple disabled={!referenceLimits}
            aria-describedby={referenceLimits ? 'playground-media-note' : undefined} onChange={addFiles} />
          {referenceLimits && (
            <p className="playground-hint" id="playground-media-note">
              {Object.entries(mediaKinds).map(([kind, { label, mib }]) =>
                `${label}最多 ${referenceLimits[kind]} 个，每个不超过 ${mib} MiB。`).join(' ')}
            </p>
          )}
          {selected.length > 0 && (
            <ul className="playground-files">
              {selected.map(({ id, file, kind }) => (
                <li key={id}>
                  <span className="playground-file-type">{mediaKinds[kind].label}</span>
                  <span className="playground-file-name">{file.name}</span>
                  <button type="button" className="text-danger" aria-label={`移除 ${file.name}`} onClick={() => {
                    setSelected(selected.filter((item) => item.id !== id));
                    setError('');
                  }}>移除</button>
                </li>
              ))}
            </ul>
          )}
        </div>
      </details>
      {error && <p className="message error" role="alert">{error}</p>}
      {mediaProblem && <p className="message error" role="alert">{mediaProblem}</p>}
    </div>
  );
}

function VideoToggle({ id, label, value, onChange }) {
  return (
    <div className="playground-field">
      <label htmlFor={id}>{label}</label>
      <select id={id} value={value} onChange={(event) => onChange(event.target.value)}>
        <option value="">模型默认</option>
        <option value="on">开启</option>
        <option value="off">关闭</option>
      </select>
    </div>
  );
}

function VideoAdvancedOptions({ settings, change, allowsOutputFormat }) {
  const configured = Boolean(settings.watermark || (allowsOutputFormat && settings.outputFormat));
  return (
    <details className="experience-advanced">
      <summary><span>高级参数</span>{configured && <small>已设置</small>}</summary>
      <div className="playground-field-pair">
        <VideoToggle id="playground-watermark" label="水印" value={settings.watermark} onChange={(value) => change('watermark', value)} />
        {allowsOutputFormat && (
          <div className="playground-field">
            <label htmlFor="playground-output-format">输出格式</label>
            <select id="playground-output-format" value={settings.outputFormat} onChange={(event) => change('outputFormat', event.target.value)}>
              <option value="">模型默认</option>
              <option value="mp4">MP4</option>
              <option value="mov">MOV</option>
            </select>
          </div>
        )}
      </div>
    </details>
  );
}

export function VideoOutput({ url, taskId, outputFormat }) {
  const [playbackError, setPlaybackError] = useState(false);
  const [downloadNotice, setDownloadNotice] = useState('');
  const download = useRef(null);
  useEffect(() => () => download.current?.abort(), []);

  async function downloadVideo() {
    if (download.current) return;
    const controller = new AbortController();
    download.current = controller;
    setDownloadNotice('正在下载…');
    try {
      const response = await fetch(url, {
        credentials: 'omit', referrerPolicy: 'no-referrer', redirect: 'error', cache: 'no-store',
        signal: AbortSignal.any([controller.signal, AbortSignal.timeout(120_000)]),
      });
      if (!response.ok) throw new Error('Video download failed');
      const blob = await response.blob();
      controller.signal.throwIfAborted();
      const source = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = source;
      const isMov = outputFormat === 'mov' || blob.type === 'video/quicktime';
      link.download = `${taskId}.${isMov ? 'mov' : 'mp4'}`;
      link.click();
      setTimeout(() => URL.revokeObjectURL(source), 1_000);
      setDownloadNotice('下载已开始。');
    } catch {
      if (!controller.signal.aborted) setDownloadNotice('请打开视频，通过播放器保存文件。链接可能已过期。');
    } finally {
      download.current = null;
    }
  }

  return (
    <>
      <video src={url} controls playsInline preload="metadata" aria-label="生成视频" onError={() => setPlaybackError(true)} />
      {playbackError && <p className="playground-preview-message" role="alert">暂时无法播放。链接可能已过期，也可能是浏览器不支持视频编码。可尝试下载到本地播放。</p>}
      <div className="playground-preview-actions row-actions">
        <button type="button" className="button primary" onClick={downloadVideo} disabled={downloadNotice === '正在下载…'}>下载视频</button>
        <a className="button secondary" href={url} target="_blank" rel="noreferrer">打开视频</a>
      </div>
      <p className="playground-preview-message" role="status">{downloadNotice || '视频链接可能过期，请及时保存。'}</p>
    </>
  );
}

function completedVideoMetadata({ id, task }) {
  const result = { id, status: 'succeeded' };
  if (Object.hasOwn(modelLabels, task?.model)) result.model = task.model;
  if (['480p', '720p', '1080p', '4k'].includes(task?.resolution)) result.resolution = task.resolution;
  if (ratios.includes(task?.ratio)) result.ratio = task.ratio;
  if (['mp4', 'mov'].includes(task?.output_format)) result.output_format = task.output_format;
  if (Number.isInteger(task?.seed) && task.seed >= -1 && task.seed <= 2 ** 31 - 1) result.seed = task.seed;
  for (const field of ['generate_audio', 'watermark']) {
    if (typeof task?.[field] === 'boolean') result[field] = task[field];
  }
  for (const field of ['duration', 'created_at', 'updated_at']) {
    const value = task?.[field];
    if (Number.isSafeInteger(value) && value > 0) result[field] = value;
  }
  const usage = {};
  for (const field of ['completion_tokens', 'total_tokens']) {
    const value = task?.usage?.[field];
    if (Number.isSafeInteger(value) && value >= 0) usage[field] = value;
  }
  if (Object.keys(usage).length) result.usage = usage;
  return result;
}

function stopInvalidKeyTracking(job) {
  let message = '';
  if (job.id) message = '可在「视频任务」查看任务状态。查询视频结果需要创建任务时使用的有效 Key。';
  else if (job.uncertain) message = '提交结果待确认。请先在「视频任务」核对，避免重复生成。';
  return { ...job, continuable: false, showTaskHistory: Boolean(message), error: Boolean(message), message };
}

function CurrentVideo({ active, job, busy, onContinue, onEnd }) {
  const [jsonTaskId, setJsonTaskId] = useState(null);
  const preview = useRef(null);
  const completed = job?.status === 'succeeded';
  const showJson = completed && jsonTaskId === job.id;
  const url = completed ? httpsVideoUrl(job.task?.content?.video_url) : null;
  const inProgress = job?.step && !job.status;
  let caption = '提交任务后在此查看进度和播放生成的视频。';
  if (inProgress) caption = job.step;
  if (job?.status) caption = Object.hasOwn(stateNotes, job.status) ? stateNotes[job.status] : '可刷新查询最新任务状态。';
  if (job?.status === 'succeeded') caption = '任务成功，暂无可播放的视频链接。';

  return (
    <section className="panel playground-result" aria-labelledby="playground-result-heading">
      <div className="panel-head">
        <h2 id="playground-result-heading">生成结果</h2>
        <div className="playground-result-controls">
          {job?.status && <Status value={job.status} />}
          {completed && (
            <div className="experience-result-actions" role="group" aria-label="结果视图">
              <button type="button" aria-pressed={!showJson} onClick={() => setJsonTaskId(null)}>预览</button>
              <button type="button" aria-pressed={showJson} onClick={() => {
                preview.current?.querySelector('video')?.pause();
                setJsonTaskId(job.id);
              }}>JSON</button>
            </div>
          )}
        </div>
      </div>
      <div ref={preview} hidden={showJson}>
        {url && active ? <VideoOutput key={url} url={url} taskId={job.id} outputFormat={job.task?.output_format} /> : (
          <div className="playground-screen">
            <span className="playground-screen-icon" aria-hidden="true">▷</span>
            <p role="status">{caption}</p>
          </div>
        )}
      </div>
      {showJson && (
        <pre className="experience-result-json playground-result-json" aria-label="视频任务 JSON" tabIndex={0}>
          {JSON.stringify(completedVideoMetadata(job), null, 2)}
        </pre>
      )}
      {job?.id && (
        <dl className="playground-task-facts">
          <div><dt>任务 ID</dt><dd><code>{job.id}</code></dd></div>
          {job.status === 'succeeded' && <div><dt>输出 Token</dt><dd>{formatNumber(job.task?.usage?.completion_tokens)}</dd></div>}
        </dl>
      )}
      {completed && <CallCharge id={job.id} />}
      {job?.message && <p className={`message ${job.error ? 'error' : 'notice'} playground-result-message`} role={job.error ? 'alert' : 'status'}>{job.message}</p>}
      {job?.showTaskHistory && (
        <div className="playground-preview-actions"><a className="button secondary" href="#tasks">查看视频任务</a></div>
      )}
      {job?.continuable && !busy && (
        <div className="playground-preview-actions row-actions">
          <button type="button" className="button primary" onClick={onContinue}>
            {job.id ? '刷新任务状态' : job.uncertain ? '核对本次提交' : '继续本次生成'}
          </button>
          <button type="button" className="button secondary" onClick={onEnd}>结束本次跟踪</button>
        </div>
      )}
    </section>
  );
}

export function Playground({ active = true, csrfToken, onExpired, videoKey, setVideoKey, onKeysChanged }) {
  const [videoKeyExpiresAt, setVideoKeyExpiresAt] = useState(null);
  const [keyError, setKeyError] = useState('');
  const [chosenModel, setChosenModel] = useState('');
  const [prompt, setPrompt] = useState('');
  const [media, setMedia] = useState([]);
  const [preparedReferences, setPreparedReferences] = useState({});
  const [duration, setDuration] = useState('4');
  const [autoDuration, setAutoDuration] = useState(false);
  const [referenceTaskType, setReferenceTaskType] = useState('reference');
  const [chosenResolution, setChosenResolution] = useState('480p');
  const [settings, setSettings] = useState({ ratio: '', audio: '', watermark: '', outputFormat: '' });
  const [job, setJob] = useState(null);
  const [busy, setBusy] = useState(false);
  const operation = useRef(null);
  const current = useRef(null);
  const catalog = useVideoModels(active, videoKey);
  const models = videoKey ? (catalog.models ?? []) : previewVideoModels;
  const model = models.find(({ id }) => id === chosenModel) ?? models[0];
  const resolutions = model?.resolutions ?? [];
  const resolution = chooseResolution(resolutions, chosenResolution);
  const taskType = model?.supportsReferenceTaskTypes && media.some(({ kind }) => kind === 'Video') ? referenceTaskType : null;
  const editingVideo = taskType === 'edit';
  const adaptiveRatio = editingVideo || taskType === 'extend';
  const useAutoDuration = autoDuration || editingVideo;
  const ratio = adaptiveRatio ? 'adaptive' : settings.ratio;
  const manualSeconds = Number(duration);
  const seconds = useAutoDuration ? -1 : manualSeconds;
  const mediaProblem = getMediaProblem(model, media);
  const validSettings = Boolean(model && !mediaProblem &&
    (useAutoDuration || (Number.isInteger(manualSeconds) && manualSeconds >= 4 && manualSeconds <= model.maxDuration)));
  const ready = Boolean(videoKey && validSettings && prompt.trim());
  const locked = busy || Boolean(job?.continuable);
  const options = {
    ...(ratio && { ratio }),
    ...(settings.audio && { generate_audio: settings.audio === 'on' }),
    ...(settings.watermark && { watermark: settings.watermark === 'on' }),
    ...(model?.allowsOutputFormat && settings.outputFormat && { output_format: settings.outputFormat }),
    ...(taskType && { omni_reference_task_type: taskType }),
  };
  const draft = {
    model: model?.id, prompt: prompt.trim(), duration: seconds, resolution, options,
    media: media.map((item) => ({ ...item, reference: preparedReferences[item.id] })),
  };
  const request = validSettings && draft.prompt
    ? currentModelCommand('video', videoRequestBody(draft, { preview: true }))
    : null;
  const estimate = active && validSettings ? {
    modality: 'video', model: model.id, duration: seconds, resolution,
    ...(ratio && { ratio }), ...(taskType && { taskType }), hasVideoInput: media.some(({ kind }) => kind === 'Video'),
  } : null;

  useEffect(() => () => operation.current?.abort(), [active]);

  function changeVideoKey(secret, expiresAt = null) {
    setVideoKey(secret);
    setVideoKeyExpiresAt(expiresAt);
    setKeyError('');
  }

  const disconnectInvalidKey = useCallback(() => {
    setVideoKey('');
    setVideoKeyExpiresAt(null);
    setKeyError('业务 Key 已失效，请连接本项目的有效 Key。');
    current.current = null;
  }, [setVideoKey]);

  useEffect(() => {
    if (catalog.error?.status !== 401 || busy) return;
    disconnectInvalidKey();
    setJob((previous) => previous?.continuable ? stopInvalidKeyTracking(previous) : previous);
  }, [catalog.error, busy, disconnectInvalidKey]);

  async function runVideo(run) {
    if (!run || operation.current || !active) return;
    if (!videoKey) {
      setJob((previous) => ({ ...previous, error: true, message: '请先验证本次生成所用的业务 Key。' }));
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;
    operation.current = controller;
    setBusy(true);
    setJob((previous) => ({ ...previous, error: false, message: '' }));
    try {
      const fingerprint = await keyFingerprint(videoKey);
      signal.throwIfAborted();
      if (run.fingerprint && run.fingerprint !== fingerprint) {
        setJob((previous) => ({ ...previous, error: true, message: '请换回本次生成所用的业务 Key。' }));
        return;
      }
      run.fingerprint = fingerprint;
      await submitVideoRun(videoKey, run, signal, (step, number, count) => {
        const name = stepNames[step];
        setJob({ step: count > 1 ? `${name}（${number}/${count}）` : name });
      }, (id, reference) => {
        setPreparedReferences((previous) => ({ ...previous, [id]: reference }));
      });
      setJob({ id: run.taskId, status: run.lastTask?.status ?? 'queued', task: run.lastTask });
      const deadline = Date.now() + 600_000;
      while (true) {
        const task = await getVideoTask(videoKey, run.taskId, signal);
        run.lastTask = task;
        if (task.status !== 'submission_unknown' && task.status !== 'submitting') run.submissionUncertain = false;
        const update = { id: task.id, status: task.status, task };
        setJob(update);
        if (!pendingStates.has(task.status)) {
          if (!terminalStates.has(task.status)) setJob({ ...update, continuable: true, uncertain: run.submissionUncertain });
          return;
        }
        if (Date.now() >= deadline) {
          setJob({ ...update, continuable: true, message: '任务仍在处理，可继续刷新状态。' });
          return;
        }
        await waitForPoll(5_000, signal);
      }
    } catch (error) {
      const definitive = error.code === 'video_submission_failed';
      const invalidKey = !signal.aborted && error.status === 401;
      let message;
      if (signal.aborted) message = '已暂停，返回后可继续本次操作。';
      else if (invalidKey) disconnectInvalidKey();
      else if (run.submissionUncertain && !run.taskId) message = '提交结果待确认。核对时会沿用原请求，避免重复生成。';
      else if (run.submissionUncertain && run.taskId) message = '提交结果待确认，可查询该任务的状态。';
      else if (!definitive) message = businessError(error);
      setJob((previous) => {
        const result = {
          id: run.taskId, task: run.lastTask,
          status: run.lastTask?.status ?? (definitive ? 'submission_failed' : run.submissionUncertain ? 'submission_unknown' : run.taskId ? 'queued' : null),
          step: previous?.step, message, error: !signal.aborted && Boolean(message),
          uncertain: run.submissionUncertain, continuable: !definitive,
        };
        return invalidKey ? stopInvalidKeyTracking(result) : result;
      });
    } finally {
      operation.current = null;
      setBusy(false);
    }
  }

  function startVideo(event) {
    event.preventDefault();
    if (!ready || locked || operation.current) return;
    const run = createVideoRun(draft);
    current.current = run;
    setJob(null);
    void runVideo(run);
  }

  function changeOption(name, value) {
    setSettings((previous) => ({ ...previous, [name]: value }));
  }

  function changeMedia(next) {
    if (!next.some(({ kind }) => kind === 'Video')) setReferenceTaskType('reference');
    setPreparedReferences((previous) => Object.fromEntries(next.filter(({ id }) => previous[id]).map(({ id }) => [id, previous[id]])));
    setMedia(next);
  }

  function endTracking() {
    if ((job?.uncertain || job?.id) && !window.confirm('结束跟踪后，已提交的任务会继续处理。可在「任务记录」中核对。确定结束跟踪？')) return;
    current.current = null;
    setJob(null);
  }

  return (
    <ExperienceFrame mode="video" model={model?.id} request={request} onApplyExample={setPrompt} examplesDisabled={locked}>
      <VideoKey active={active} csrfToken={csrfToken} onExpired={onExpired} videoKey={videoKey} expiresAt={videoKeyExpiresAt}
        onKeyChange={changeVideoKey} onKeysChanged={onKeysChanged} working={busy} connectionError={keyError} />
      <div className="playground-layout">
        <section className="panel" aria-labelledby="playground-form-heading">
          <div className="panel-head"><h2 id="playground-form-heading">生成设置</h2></div>
          <form className="playground-form" onSubmit={startVideo}>
            <fieldset disabled={locked}>
              <div className="playground-field">
                <label htmlFor="playground-model">模型</label>
                <select id="playground-model" value={model?.id ?? ''} disabled={!models.length} onChange={(event) => {
                  const next = models.find(({ id }) => id === event.target.value);
                  if (!next) return;
                  setChosenModel(next.id);
                  if (!next.supportsReferenceTaskTypes) setReferenceTaskType('reference');
                  if (manualSeconds > next.maxDuration) setDuration(String(next.maxDuration));
                  setChosenResolution(chooseResolution(next.resolutions, resolution));
                }}>
                  {!models.length && <option value="">{!videoKey ? '连接 API Key 后选择' : '选择模型'}</option>}
                  {models.map(({ id }) => <option value={id} key={id}>{modelLabels[id] ?? id}</option>)}
                </select>
                {models.length > 0 && <p className="playground-hint">{videoKey ? `当前 Key 可体验 ${models.length} 款视频模型。` : '可先预览参数和费用，连接项目 Key 后确认可用模型。'}</p>}
                {videoKey && !catalog.error && !models.length && (
                  <p className="playground-hint" role="status">{catalog.models ? '当前没有可用的 Seedance 模型。' : '正在加载模型…'}</p>
                )}
                {catalog.error && (
                  <div className="playground-model-error">
                    <p role="alert">{businessError(catalog.error)}</p>
                    <button type="button" className="button secondary" onClick={catalog.reload}>重新加载模型</button>
                  </div>
                )}
              </div>
              <div className="playground-field">
                <label htmlFor="playground-prompt">提示词</label>
                <textarea id="playground-prompt" required rows={5} maxLength={4000} value={prompt}
                  placeholder="描述画面、主体动作和镜头变化" onChange={(event) => setPrompt(event.target.value)} />
              </div>
              <ReferenceFiles key={model?.id} selected={media} setSelected={changeMedia}
                referenceLimits={model?.referenceLimits} mediaProblem={mediaProblem} />
              {taskType && (
                <div className="playground-field">
                  <label htmlFor="playground-task-type">任务类型</label>
                  <select id="playground-task-type" value={taskType} aria-describedby="playground-task-type-note"
                    onChange={(event) => setReferenceTaskType(event.target.value)}>
                    <option value="reference">参考生视频</option>
                    <option value="edit">视频编辑</option>
                    <option value="extend">视频延长</option>
                  </select>
                  <p className="playground-hint" id="playground-task-type-note">
                    {editingVideo ? '待编辑视频需为 4–30 秒。生成时沿用原视频的比例和时长。'
                      : adaptiveRatio ? '延长时沿用原视频的比例，可设置生成时长。'
                        : '用参考素材生成新视频。编辑或延长原视频时，请选择对应的任务类型。'}
                  </p>
                </div>
              )}
              <div className="playground-field-pair">
                <div className="playground-field">
                  <label htmlFor="playground-duration">时长（秒）</label>
                  <input id="playground-duration" type="number" required min={4} max={model?.maxDuration}
                    value={useAutoDuration ? '' : duration} disabled={!model || useAutoDuration} placeholder={useAutoDuration ? '由模型决定' : undefined}
                    onChange={(event) => setDuration(event.target.value)} />
                  <label className="playground-inline-check">
                    <input type="checkbox" checked={useAutoDuration} disabled={editingVideo}
                      onChange={(event) => setAutoDuration(event.target.checked)} />
                    自动时长
                  </label>
                </div>
                <div className="playground-field">
                  <label htmlFor="playground-resolution">分辨率</label>
                  <select id="playground-resolution" value={resolution} disabled={!model} onChange={(event) => setChosenResolution(event.target.value)}>
                    {resolutions.map((item) => <option key={item} value={item}>{item === '4k' ? '4K' : item}</option>)}
                  </select>
                  {resolution === '4k' && <p className="playground-hint">4K 视频使用 H.265 编码。若浏览器无法预览，可以下载后用本地播放器打开。</p>}
                </div>
              </div>
              <div className="playground-field-pair">
                <div className="playground-field">
                  <label htmlFor="playground-ratio">画面比例</label>
                  <select id="playground-ratio" value={ratio} disabled={adaptiveRatio} onChange={(event) => changeOption('ratio', event.target.value)}>
                    <option value="">模型默认</option>
                    {ratios.map((ratio) => <option value={ratio} key={ratio}>{ratio === 'adaptive' ? '自适应' : ratio}</option>)}
                  </select>
                </div>
                <VideoToggle id="playground-audio" label="生成音频" value={settings.audio} onChange={(value) => changeOption('audio', value)} />
              </div>
              <VideoAdvancedOptions settings={settings} change={changeOption} allowsOutputFormat={model?.allowsOutputFormat} />
              <PriceEstimate inputs={estimate} csrfToken={csrfToken} />
              <div className="playground-submit experience-submit-actions">
                <button className="button primary" disabled={!ready} type="submit">生成视频</button>
                <CopyCurrentRequest request={request} />
              </div>
              {request?.note && <p className="playground-hint">{request.note}</p>}
            </fieldset>
          </form>
        </section>
        <CurrentVideo active={active} job={job} busy={busy} onContinue={() => runVideo(current.current)} onEnd={endTracking} />
      </div>
    </ExperienceFrame>
  );
}
