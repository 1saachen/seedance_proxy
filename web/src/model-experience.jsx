import { useId, useRef, useState } from 'react';
import { buildModelApiExample, MODEL_EXPERIENCE_CONTENT } from './model-experience-content.js';
import './model-experience.css';

const views = [
  { id: 'playground', label: '在线体验' },
  { id: 'api', label: 'API' },
  { id: 'examples', label: '示例' },
];

const documentation = {
  text: '/docs/#chat',
  image: '/docs/#images',
  video: '/api/customer/docs/video#create-video',
};

function ApiExample({ mode, model, content }) {
  const [notice, setNotice] = useState('');
  const command = buildModelApiExample(mode, { model });

  async function copy() {
    try {
      await navigator.clipboard.writeText(command);
      setNotice('已复制');
    } catch {
      setNotice('无法复制，请选中代码手动复制。');
    }
  }

  return (
    <section className="panel experience-reference" aria-label="API 示例">
      <div className="experience-code-head">
        <p><span>POST</span> <code>{content.endpoint}</code></p>
        <button className="button secondary" type="button" onClick={copy}>复制命令</button>
      </div>
      <pre tabIndex={0} aria-label="Bash 请求示例"><code>{command}</code></pre>
      <div className="experience-code-foot">
        <div>
          <p>运行前设置站点地址 <code>BASE_URL</code> 和业务 Key <code>API_KEY</code>。</p>
          {mode !== 'text' && <p>为每次新生成设置新的 <code>IDEMPOTENCY_KEY</code>，重试同一请求时沿用原值。</p>}
          {mode === 'video' && <p>提交后用返回的任务 ID <a href="/api/customer/docs/video#tasks">查询视频状态</a>。</p>}
        </div>
        <a href={documentation[mode]}>接口文档</a>
        {notice && <p role="status">{notice}</p>}
      </div>
    </section>
  );
}

export function ExperienceFrame({ mode, model, onApplyExample, examplesDisabled, controls, children }) {
  const [active, setActive] = useState('playground');
  const id = useId();
  const tabs = useRef({});
  const playground = useRef(null);
  const content = MODEL_EXPERIENCE_CONTENT[mode];

  function selectView(view) {
    if (active === 'playground' && view !== active) playground.current?.querySelector('video')?.pause();
    setActive(view);
  }

  function moveTab(event, index) {
    let next;
    switch (event.key) {
      case 'ArrowLeft': next = (index + views.length - 1) % views.length; break;
      case 'ArrowRight': next = (index + 1) % views.length; break;
      case 'Home': next = 0; break;
      case 'End': next = views.length - 1; break;
      default: return;
    }
    event.preventDefault();
    const { id: view } = views[next];
    selectView(view);
    tabs.current[view]?.focus();
  }

  return (
    <div className="experience">
      <div className="experience-bar">
        <div className="experience-tabs" role="tablist" aria-label="体验视图">
          {views.map(({ id: view, label }, index) => (
            <button key={view} type="button" role="tab" id={`${id}-${view}-tab`}
              ref={(button) => { tabs.current[view] = button; }} aria-selected={active === view}
              aria-controls={`${id}-${view}`} tabIndex={active === view ? 0 : -1}
              onClick={() => selectView(view)} onKeyDown={(event) => moveTab(event, index)}>{label}</button>
          ))}
        </div>
        {controls}
      </div>
      <div className="experience-view" ref={playground} role="tabpanel" id={`${id}-playground`} aria-labelledby={`${id}-playground-tab`}
        hidden={active !== 'playground'}>{children}</div>
      <div className="experience-view" role="tabpanel" id={`${id}-api`} aria-labelledby={`${id}-api-tab`}
        hidden={active !== 'api'}>
        {active === 'api' && <ApiExample key={`${mode}:${model ?? ''}`} {...{ mode, model, content }} />}
      </div>
      <div className="experience-view" role="tabpanel" id={`${id}-examples`} aria-labelledby={`${id}-examples-tab`}
        hidden={active !== 'examples'}>
        <ul className="panel experience-examples">
          {content.examples.map(({ id: exampleId, label, description, prompt }) => (
            <li key={exampleId}>
              <div>
                <h2>{label}</h2>
                {description && <p>{description}</p>}
                <p className="experience-prompt">{prompt}</p>
              </div>
              <button className="button secondary" type="button" aria-label={`使用提示词 ${label}`} disabled={examplesDisabled} onClick={() => {
                onApplyExample(prompt);
                selectView('playground');
                tabs.current.playground?.focus();
              }}>使用提示词</button>
            </li>
          ))}
        </ul>
      </div>
    </div>
  );
}
