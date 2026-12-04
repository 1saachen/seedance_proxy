import { customerApi } from './api.js';

const workspaceLink = document.querySelector('[data-workspace-link]');
let pending;

async function refreshWorkspaceLink() {
  pending?.abort();
  const controller = new AbortController();
  pending = controller;
  let label = '返回工作台';
  try {
    await customerApi.me(controller.signal);
  } catch (error) {
    label = error.status === 401 ? '登录工作台' : '工作台';
  }
  if (!controller.signal.aborted) workspaceLink.textContent = label;
}

refreshWorkspaceLink();
window.addEventListener('focus', refreshWorkspaceLink);
window.addEventListener('pageshow', (event) => {
  if (event.persisted) refreshWorkspaceLink();
});
