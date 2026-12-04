import { httpsImageUrl } from './model-api.js';
import { customImageSizeError } from './model-image-size.js';

export const GLM_54 = 'glm-5.4';
const modelAliases = {
  text: ['doubao-seed-2.1-lite', 'doubao-seed-2.1-pro', GLM_54],
  image: ['doubao-seedream-5.5', 'doubao-seedream-5.0-pro'],
};

export const MODEL_EXPERIENCE_PREVIEW_MODELS = Object.entries(modelAliases)
  .flatMap(([type, ids]) => ids.map((id) => ({ id, type })));

export const MODEL_EXPERIENCE_CONTENT = {
  text: {
    endpoint: '/v1/chat/completions',
    defaultModel: modelAliases.text[0],
    examples: [
      {
        id: 'text-summary',
        label: '整理会议纪要',
        description: '提取决定和待办',
        prompt: '请把这段会议记录整理为「已决定」和「待跟进」。周五发布新版首页，保留现有导航。设计周三交付两张首图，研发周四验证移动端布局。发布日期如有变化，周四下班前同步给全组。',
      },
      {
        id: 'text-copy',
        label: '撰写活动文案',
        description: '按要求输出标题和正文',
        prompt: '为一家海边咖啡馆写三条夏日冷萃发布文案。每条包含 12 个字以内的标题和 40 个字以内的正文。语气轻松，突出海盐风味和午后场景。',
      },
      {
        id: 'text-translation',
        label: '翻译产品提示',
        description: '保留界面短句的语气',
        prompt: '将下面的界面提示翻译成自然、精简的英语。保留三个独立句子，每行一句。文件已上传。生成结果准备就绪。此链接将在 24 小时后过期。',
      },
    ],
  },
  image: {
    endpoint: '/v1/images/generations',
    defaultModel: modelAliases.image[0],
    examples: [
      {
        id: 'image-tram',
        label: '雨夜电车',
        description: '电影感街景',
        prompt: '蓝调时刻的海滨小镇，一辆红色电车停在雨后的石板街上。暖黄色车灯映在积水中，远处海面有薄雾。低机位构图，电影剧照质感，画面中没有文字。',
      },
      {
        id: 'image-product',
        label: '产品棚拍',
        description: '单主体和干净的背景',
        prompt: '一只哑光深蓝保温杯立在浅灰色石台上，左上方的柔光照亮杯口和杯身曲线，右侧保留留白。真实商业摄影，细微磨砂质感，画面中没有文字或标志。',
      },
      {
        id: 'image-coast',
        label: '海岸插画',
        description: '低饱和旅行插图',
        prompt: '用低饱和蓝绿与暖米色画一幅海岸步道插画。近景是白色栏杆和野花，远景有小灯塔与层层海浪。纸张颗粒细腻，适合旅行手册插图，画面中没有文字。',
      },
    ],
  },
  video: {
    endpoint: '/api/v3/contents/generations/tasks',
    defaultModel: 'doubao-seedance-2.5',
    examples: [
      {
        id: 'video-tram',
        label: '电车跟拍',
        description: '跟随主体移动',
        prompt: '镜头从侧后方缓慢跟随一辆红色电车穿过雨后的海滨街道。车灯划过积水，远处薄雾随海风轻动，保持连续跟拍直到电车驶向路口。',
      },
      {
        id: 'video-product',
        label: '产品环绕',
        description: '平缓移动的产品镜头',
        prompt: '在柔和的棚拍光线下，镜头沿弧线缓慢环绕一只放在浅灰石台上的深蓝保温杯。焦点始终停留在杯身，光线沿磨砂表面滑过，背景简洁。',
      },
      {
        id: 'video-shore',
        label: '潮汐延时',
        description: '固定机位和节奏变化',
        prompt: '固定广角镜头记录清晨的礁石海岸，潮水反复漫过近处的礁石，海面上的云缓慢散开，阳光逐渐照亮远方的灯塔。自然颜色，稳定构图。',
      },
    ],
  },
};

export function modelRequestDraft(mode, { model, prompt, textSettings = {}, imageSettings = {} }) {
  const text = prompt.trim();
  if (!model) return {};
  if (mode === 'text') {
    const body = { model, messages: [{ role: 'user', content: text }] };
    for (const [name, field, min, max] of [
      ['maxTokens', 'max_tokens', 1, 65536], ['temperature', 'temperature', 0, 2], ['topP', 'top_p', 0, 1],
    ]) {
      if (!textSettings[name]) continue;
      const value = Number(textSettings[name]);
      if (!Number.isFinite(value) || value < min || value > max || (field === 'max_tokens' && !Number.isInteger(value))) {
        return { problem: '请检查高级参数的数值范围。' };
      }
      body[field] = value;
    }
    const thinking = model === GLM_54 ? 'enabled' : textSettings.thinking;
    if (thinking) body.thinking = { type: thinking };
    return { body };
  }
  const { imageUrl, size, customSize, outputFormat, watermark } = imageSettings;
  const body = { model, prompt: text };
  if (imageUrl?.trim()) {
    body.image = httpsImageUrl(imageUrl.trim());
    if (!body.image) return { problem: '请输入公开的 HTTPS 参考图地址。' };
  }
  if (size) {
    body.size = size === 'custom' ? customSize.trim() : size;
    if (size === 'custom') {
      const problem = customImageSizeError(body.size, model);
      if (problem) return { problem };
    }
  }
  if (outputFormat) body.output_format = outputFormat;
  if (watermark) body.watermark = watermark === 'true';
  return { body };
}

export function buildModelApiExample(mode, { model } = {}) {
  const { endpoint, defaultModel, examples } = MODEL_EXPERIENCE_CONTENT[mode];
  const alias = model || defaultModel;
  const text = examples[0].prompt;

  let body;
  if (mode === 'text') {
    body = { model: alias, messages: [{ role: 'user', content: text }] };
  } else if (mode === 'image') {
    body = { model: alias, prompt: text, response_format: 'url' };
  } else {
    body = { model: alias, content: [{ type: 'text', text }], duration: 5, resolution: '720p', ratio: '16:9' };
  }

  return buildRequestCommand(endpoint, body, mode);
}

function buildRequestCommand(endpoint, body, mode) {
  return [
    'curl -fsS "$BASE_URL' + endpoint + '" \\',
    '  -H "Authorization: Bearer $API_KEY" \\',
    "  -H 'Content-Type: application/json' \\",
    ...(mode === 'text' ? [] : ['  -H "Idempotency-Key: $IDEMPOTENCY_KEY" \\']),
    "  --data-binary @- <<'JSON'",
    JSON.stringify(body, null, 2),
    'JSON',
  ].join('\n');
}

export function currentModelCommand(mode, body) {
  if (!body) return null;
  let note = '';
  if (mode === 'image' && body.image) note = '命令包含当前参考图地址，请按需分享。';
  if (mode === 'video' && body.content.some((item) => item[item.type]?.url?.includes('<'))) {
    note = '请先登记本地参考素材，使用状态为 Active 的本站素材 ID 替换命令中的占位符。';
  }
  return { command: buildRequestCommand(MODEL_EXPERIENCE_CONTENT[mode].endpoint, body, mode), note };
}
