import {mountAlert, mountLive} from './live.js';
import {mountRecords} from './records.js';
import {mountSettings, foregroundAlert, prepareNotifications} from './settings.js';

const byId = id => document.getElementById(id);
const sections = {
  print: ['출력', 'M6 8V3h12v5M6 17H3V8h18v9h-3M6 14h12v7H6zM17 11h1'],
  dashboard: ['대시보드', 'M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z'],
  preflight: ['출력 전 점검', 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M8 12l3 3 5-6'],
  jobs: ['작업 기록', 'M3 11a9 9 0 1 1 2 7M3 5v6h6M12 7v6l3 2'],
  materials: ['필라멘트', 'M21 12a9 9 0 1 1-18 0 9 9 0 1 1 18 0M16 12a4 4 0 1 1-8 0 4 4 0 1 1 8 0M12 21h10'],
  maintenance: ['정비', 'M14 4a6 6 0 0 0-3 7L3 19l2 2 8-8a6 6 0 0 0 8-7l-4 4-3-3 4-4a6 6 0 0 0-4 1Z'],
  settings: ['설정', 'M3 6h4m4 0h10M3 12h10m4 0h4M3 18h4m4 0h10M7 4h4v4H7zM13 10h4v4h-4zM7 16h4v4H7z']
};
const menu = byId('menu');
const tabs = byId('tabs');
const picker = byId('printers');
const warning = byId('warning');
const printerPattern = /^(main|p1s-[0-9a-f]{16})$/;
const stored = localStorage.getItem('printowl.printer');
let printer = printerPattern.test(stored) ? stored : 'main';
let section, live, viewController, pollController, timer, toastTimer;
let latest, renderAlert, lastDirectory = 0, loadingDirectory = false;
let choices = [];

function toast(text) {
  clearTimeout(toastTimer);
  const box = byId('toast');
  box.textContent = text;
  box.hidden = false;
  toastTimer = setTimeout(() => { box.hidden = true; }, 3400);
}

function navItem(label, path, name) {
  const item = document.createElement(name ? 'a' : 'button');
  if (name) item.href = '#' + name;
  // All icon paths and labels are fixed here, never interpolated from the printer.
  item.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="' + path + '"/></svg>';
  item.append(label);
  return item;
}
for (const [name, [label, path]] of Object.entries(sections)) {
  const item = navItem(label, path, name);
  if (['dashboard', 'preflight', 'settings'].includes(name)) {
    menu.querySelector('nav').append(item.cloneNode(true));
    item.className = 'extra';
  }
  tabs.append(item);
}
const more = navItem('더보기', 'M5 12h1m5 0h1m5 0h1');
tabs.append(more);
more.onclick = () => menu.showModal();
menu.onclick = event => {
  if (event.target === menu || event.target.closest('button,a')) menu.close();
};

const errors = {
  400: '입력한 값과 날짜를 확인하세요.',
  403: '접근이 거부됐습니다. Tailscale 소유자 계정을 확인하세요.',
  404: '대상을 찾지 못했습니다. 프린터 목록과 서버 버전을 확인하세요.',
  405: '이 서버에서 지원하지 않는 기능입니다.',
  409: '기록이 변경됐습니다. 새로고침 후 다시 확인하세요.',
  429: '잠시 후 다시 시도하세요.',
  502: '알림 서비스가 발송을 수락하지 않았습니다.',
  503: '서버가 요청을 처리하지 못했습니다.'
};

async function request(path, signal, data) {
  signal.throwIfAborted();
  const controller = new AbortController();
  const cancel = () => controller.abort();
  signal.addEventListener('abort', cancel, {once: true});
  const timeout = setTimeout(cancel, path.endsWith('/test') ? 25000 : 6500);
  try {
    const options = {signal: controller.signal, cache: 'no-store', redirect: 'error', credentials: 'same-origin'};
    if (data !== undefined) {
      options.method = 'POST';
      options.headers = {'Content-Type': 'application/json'};
      options.body = JSON.stringify(data);
    }
    const reply = await fetch(path, options);
    if (!reply.ok) {
      throw Object.assign(Error(errors[reply.status] || '서버 오류 · HTTP ' + reply.status), {status: reply.status});
    }
    return await reply.json();
  } catch (error) {
    if (error.status || signal.aborted) throw error;
    if (error instanceof SyntaxError) throw Error('응답 형식 오류 · 서버 주소와 버전을 확인하세요.');
    throw Error('연결 끊김 · 인터넷과 Tailscale, 집 서버의 실행 상태를 확인하세요.');
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener('abort', cancel);
  }
}

function context(signal, id) {
  const prefix = id === 'main' ? '' : '/p/' + id;
  const url = path => prefix + path;
  return {
    signal, url, toast, refresh,
    get: path => request(url(path), signal),
    post: (path, data) => request(url(path), signal, data)
  };
}

function mount() {
  viewController?.abort();
  live?.destroy();
  live = null;
  viewController = new AbortController();
  const root = document.createElement('div');
  byId('view').replaceChildren(root);
  document.querySelector('h1').textContent = sections[section][0];
  document.title = sections[section][0] + ' · printowl';
  for (const item of document.querySelectorAll('nav a')) {
    if (item.hash === '#' + section) item.setAttribute('aria-current', 'page');
    else item.removeAttribute('aria-current');
  }
  if (menu.querySelector('[aria-current]')) more.setAttribute('aria-current', 'page');
  else more.removeAttribute('aria-current');
  const ctx = context(viewController.signal, printer);
  renderAlert = mountAlert(warning, ctx);
  if (section === 'print') {
    live = mountLive(root, ctx);
    if (latest) live.update(latest);
  } else if (section === 'settings') {
    mountSettings(root, context(viewController.signal, 'main'));
  } else {
    mountRecords(root, section, ctx).catch(error => {
      if (!ctx.signal.aborted) root.textContent = error.message;
    });
  }
  renderAlert(latest?.vision.alert);
}

function displayChoices() {
  const selected = choices.find(item => item.id === printer);
  const list = selected ? choices : [{id: printer, name: '선택한 프린터 확인 중'}, ...choices];
  const states = {PRINTING: '출력 중', PAUSED: '일시정지', COMPLETED: '완료', IDLE: '대기', CANCELED: '취소', FAILED: '실패'};
  picker.replaceChildren(...list.map(item => {
    const pct = Number.isFinite(item.progress_pct) ? ' ' + Math.floor(item.progress_pct) + '%' : '';
    return new Option((item.alert ? '경고 · ' : '') + item.name + ' · ' + (states[item.state] || '수신 대기') + pct, item.id);
  }));
  picker.value = printer;
  picker.hidden = list.length < 2;
  byId('single').textContent = picker.hidden ? (selected?.name || '') : '';
}

async function directory(signal) {
  if (loadingDirectory) return;
  loadingDirectory = true;
  try {
    const data = await request('/api/v1/printers', signal);
    if (signal.aborted || !Array.isArray(data.printers)) return;
    choices = data.printers.filter(item => printerPattern.test(item.id));
    lastDirectory = Date.now();
    displayChoices();
  } catch {
    if (!signal.aborted) {
      choices = choices.map(({id, name}) => ({id, name}));
      displayChoices();
    }
  } finally { loadingDirectory = false; }
}

function connection(error) {
  const status = byId('connection');
  status.textContent = error ? '연결 확인 필요' : '원격 연결됨';
  status.dataset.tone = error ? 'bad' : 'ok';
  const issue = byId('issue');
  issue.hidden = !error;
  issue.textContent = error?.message || '';
  if (error && section !== 'settings') {
    const link = document.createElement('a');
    link.href = '#settings';
    link.textContent = '연결 설정';
    issue.append(' ', link);
  }
}

async function refresh() {
  clearTimeout(timer);
  pollController?.abort();
  pollController = new AbortController();
  const signal = pollController.signal;
  if (document.hidden) return;
  if (Date.now() - lastDirectory >= 10000) directory(viewController.signal);
  try {
    const data = await context(signal, printer).get('/api/v1/print');
    if (signal.aborted) return;
    if (data?.version !== 1 || !data.print || !data.vision) throw Error('서버 응답 오류 · printowl 버전을 확인하세요.');
    latest = data;
    connection(null);
    live?.update(data);
    foregroundAlert(data, printer, toast);
  } catch (error) {
    if (signal.aborted) return;
    latest = null;
    connection(error);
    lastDirectory = 0;
    choices = choices.map(({id, name}) => ({id, name}));
    displayChoices();
    if ([403, 401].includes(error.status)) {
      choices = [];
      displayChoices();
      if (section !== 'settings') mount();
    }
    live?.update(null);
  } finally {
    if (!signal.aborted) {
      renderAlert(latest?.vision.alert);
      timer = setTimeout(refresh, 2000);
    }
  }
}

function navigate() {
  const [key, id] = location.hash.slice(1).split('/');
  const tab = key || localStorage.getItem('printowl.section');
  section = Object.hasOwn(sections, tab) ? tab : 'print';
  localStorage.setItem('printowl.section', section);
  if (printerPattern.test(id)) {
    printer = id;
    localStorage.setItem('printowl.printer', printer);
    history.replaceState(null, '', '#' + section);
    latest = null;
    lastDirectory = 0;
    displayChoices();
  }
  menu.close();
  mount();
  window.scrollTo(0, 0);
  refresh();
}
picker.onchange = () => { location.hash = section + '/' + picker.value; };
byId('refresh').onclick = async () => {
  lastDirectory = 0;
  if (section !== 'print') mount();
  byId('refresh').disabled = true;
  await refresh();
  byId('refresh').disabled = false;
};
window.addEventListener('hashchange', navigate);
window.addEventListener('online', refresh);
document.addEventListener('visibilitychange', () => {
  if (document.hidden) {
    latest = null;
    live?.update(null);
    renderAlert(latest?.vision.alert);
  }
  refresh();
});
navigator.serviceWorker?.addEventListener('message', event => {
  if (/^#(print|maintenance)(\/(main|p1s-[0-9a-f]{16}))?$/.test(event.data?.hash)) {
    if (location.hash === event.data.hash) navigate();
    else location.hash = event.data.hash;
  }
});
prepareNotifications();
navigate();
