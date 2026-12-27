const base = '/api/v1/webpush/';
const deviceKey = 'printowl.registration';
const foregroundKey = 'printowl.foreground';
const serverKey = 'printowl.server';
const standalone = () => navigator.standalone || matchMedia('(display-mode: standalone)').matches;
let installedWorker, installPrompt, pushActive = false;
const canNotify = () => installedWorker && 'Notification' in window;
const canPush = () => canNotify() && 'PushManager' in window;
const permissionHint = '기기 설정에서 printowl의 알림을 허용하세요.';

window.addEventListener('beforeinstallprompt', event => {
  event.preventDefault();
  installPrompt = event;
  const button = document.getElementById('install-button');
  if (button) button.hidden = false;
});

async function digest(id) {
  if (!id) return null;
  const bytes = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(id));
  return Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, '0')).join('');
}

export async function prepareNotifications() {
  if (!navigator.serviceWorker) return;
  try {
    await navigator.serviceWorker.register('/app/sw.js', {scope: '/app/', updateViaCache: 'none'});
    installedWorker = await navigator.serviceWorker.ready;
    window.dispatchEvent(new Event('printowl-ready'));
    const id = localStorage.getItem(deviceKey);
    if (!id || !canPush() || Notification.permission !== 'granted') return;
    const subscription = await installedWorker.pushManager.getSubscription();
    if (!subscription) return;
    // Refresh a rotated endpoint only for this still-registered device.
    const response = await fetch(base + 'status', {cache: 'no-store', redirect: 'error'});
    if (!response.ok || (await response.json()).registration_hash !== await digest(id)) return;
    if (localStorage.getItem(deviceKey) !== id) return;
    pushActive = true;
    await fetch(base + 'register', {method: 'POST', headers: {'Content-Type': 'application/json'},
      redirect: 'error', body: JSON.stringify({registration_id: id, subscription})});
  } catch { /* Settings reports unavailable permissions or server on demand. */ }
}

export async function foregroundAlert(data, printer, toast) {
  const alert = data.vision.alert;
  if (!alert?.id || alert.reviewed_normal === true || (!alert.reminder_number && alert.reviewed_normal != null)
      || document.hidden || !canNotify() || Notification.permission !== 'granted'
      || localStorage.getItem(foregroundKey) !== 'on' || pushActive) return;
  const tag = printer + '/' + alert.id + '/' + (alert.reminder_number || 1);
  const key = 'printowl.alert.' + printer;
  if (sessionStorage.getItem(key) === tag) return;
  sessionStorage.setItem(key, tag);
  try {
    await installedWorker.showNotification(alert.title || 'printowl', {
      body: alert.detail, tag, data: {printer, section: 'print'}, icon: '/app/icon-192.png'
    });
  } catch { toast('시스템 알림을 표시할 수 없습니다. 알림 권한을 확인하세요.'); }
}

function privateServer(value) {
  if (!/^https:\/\/[a-z0-9.-]+\.ts\.net(?::443|:8443)?\/?$/i.test(value)) return null;
  const url = new URL(value);
  const parts = url.hostname.split('.');
  if (parts.length !== 4 || !parts.every(label => /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/.test(label))) return null;
  return url.origin;
}

function serverPreferences(find, ctx) {
  find('address').textContent = location.origin;
  const saved = find('open');
  function display() {
    const address = privateServer(localStorage.getItem(serverKey) || '');
    find('server').value = address || '';
    find('clear').hidden = !address;
    saved.hidden = !address;
    find('copy').hidden = !address;
    if (address) saved.href = address + '/app/';
    else saved.removeAttribute('href');
  }
  display();
  find('save').onclick = () => {
    const address = privateServer(find('server').value.trim());
    if (!address) return ctx.toast('전체 .ts.net HTTPS 주소를 입력하세요. 기본 포트와 8443을 지원합니다.');
    localStorage.setItem(serverKey, address);
    display();
    ctx.toast('주소를 저장했습니다.');
  };
  find('clear').onclick = () => {
    localStorage.removeItem(serverKey);
    display();
  };
  find('copy').onclick = async () => {
    try {
      await navigator.clipboard.writeText(saved.href);
      ctx.toast('주소를 복사했습니다. Safari 주소창에 붙여 넣으세요.');
    } catch { ctx.toast('저장한 서버 링크를 길게 눌러 복사하세요.'); }
  };
  const capabilities = {
    job_months: '월별 작업 기록', spool_registration: '스풀 등록', part_maintenance: '부품별 정비',
    maintenance_hours: '사용시간', maintenance_edit: '정비 편집', active_filament: '공급원과 설정',
    vision_review: '경고 확인', vision_feedback: '경고 사진', web_push: '웹 푸시'
  };
  const check = find('check');
  check.onclick = async () => {
    check.disabled = true;
    const message = find('version');
    message.textContent = '서버 확인 중…';
    try {
      const data = await ctx.get('/api/v1/version');
      if (typeof data.version !== 'string' || !Array.isArray(data.capabilities)) throw Error('서버 버전 응답 오류');
      const missing = Object.keys(capabilities).filter(key => !data.capabilities.includes(key)).map(key => capabilities[key]);
      message.textContent = '서버 ' + data.version + ' · ' + new Date().toLocaleString('ko-KR') + ' 확인 · '
        + (missing.length ? '지원 확인 필요 · ' + missing.join(', ') : '모든 기능 지원');
    } catch (error) {
      message.textContent = error.status === 404 ? '버전 조회를 지원하는 서버로 업데이트하세요.' : error.message;
    } finally { check.disabled = false; }
  };
  check.click();
  find('reload').onclick = () => location.reload();
}

function delivery(label, result) {
  if (!result) return '';
  const outcomes = {claimed: '발송 중', withdrawn: '철회', unknown: '결과 미확인', rejected: '거절', accepted: '발송 수락'};
  return label + ' · ' + new Date(result.at * 1000).toLocaleString('ko-KR') + ' · '
    + (outcomes[result.outcome] || '결과 미확인') + (result.received_at ? ' · 브라우저 수신 확인' : ' · 수신 미확인');
}

function pushPreferences(find, ctx) {
  const message = find('push-status');
  const enable = find('enable');
  const disable = find('disable');
  const test = find('test');
  const foreground = find('foreground');
  const buttons = [enable, disable, test];
  let state, ours, busy = false;
  let generation = 0;

  function permissionControls() {
    foreground.disabled = !canNotify();
    foreground.checked = !!canNotify() && Notification.permission === 'granted' && localStorage.getItem(foregroundKey) === 'on';
  }

  async function readStatus() {
    if (busy || ctx.signal.aborted) return;
    const current = ++generation;
    permissionControls();
    try {
      const status = await ctx.get(base + 'status');
      const id = localStorage.getItem(deviceKey);
      const matches = status.registered && status.registration_hash === await digest(id);
      const subscription = canPush() && await installedWorker.pushManager.getSubscription();
      if (current !== generation || ctx.signal.aborted || busy) return;
      state = status;
      ours = matches;
      if (id && !matches) localStorage.removeItem(deviceKey);
      const active = matches && subscription && Notification.permission === 'granted';
      pushActive = Boolean(active);
      enable.hidden = !status.configured || !canPush() || active || (status.registered && !matches);
      disable.hidden = !status.registered;
      disable.textContent = matches ? '알림 끄기' : '이전 기기 등록 해제';
      test.hidden = !active;
      if (!status.configured) message.textContent = '집 서버에 푸시 포함 업데이트가 필요합니다.';
      else if (status.registered && !matches) message.textContent = '다른 기기 또는 이전 설치에 알림이 등록돼 있습니다.';
      else if (!canPush()) message.textContent = 'iPhone은 홈 화면에 추가한 아이콘으로 열어 주세요. 브라우저의 푸시 지원도 확인하세요.';
      else if (active) message.textContent = '이 기기에 등록했습니다.';
      else message.textContent = Notification.permission === 'denied' ? permissionHint : '알림을 켜면 출력 이상을 이 기기로 보냅니다.';
      find('history').textContent = [delivery('시험', status.last_test), delivery('경고', status.last_alert)].filter(Boolean).join('\n');
    } catch (error) {
      if (current === generation && !busy) message.textContent = error.message;
    }
  }

  async function action(work) {
    if (busy) return;
    busy = true;
    buttons.forEach(button => { button.disabled = true; });
    try {
      await work();
      busy = false;
      await readStatus();
    } catch (error) {
      message.textContent = error.status === 409 ? '알림 등록이 변경됐습니다. 다시 조회하세요.' :
        error.name === 'NotAllowedError' ? permissionHint : error.message;
    } finally {
      busy = false;
      buttons.forEach(button => { button.disabled = false; });
    }
  }

  enable.onclick = () => action(async () => {
    const publicKey = Uint8Array.from(atob(state.public_key.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
    const manager = installedWorker.pushManager;
    if (Notification.permission === 'denied') throw Error(permissionHint);
    // Request the subscription directly in the tap handler for iOS user activation.
    let subscription = Notification.permission === 'default'
      ? await manager.subscribe({userVisibleOnly: true, applicationServerKey: publicKey})
      : await manager.getSubscription();
    const oldKey = subscription?.options.applicationServerKey;
    if (oldKey && !publicKey.every((byte, i) => new Uint8Array(oldKey)[i] === byte)) {
      await subscription.unsubscribe();
      subscription = null;
    }
    subscription ||= await manager.subscribe({userVisibleOnly: true, applicationServerKey: publicKey});
    const registration_id = localStorage.getItem(deviceKey) || crypto.randomUUID();
    localStorage.setItem(deviceKey, registration_id);
    await ctx.post(base + 'register', {registration_id, subscription});
    pushActive = true;
    ctx.toast('등록했습니다. 테스트 알림으로 수신을 확인하세요.');
  });
  disable.onclick = () => {
    if (!ours && !confirm('기존 웹앱에서 잠금 화면 알림을 받지 못하게 됩니다. 등록을 해제할까요?')) return;
    action(async () => {
      await ctx.post(base + 'unregister', ours ? {registration_id: localStorage.getItem(deviceKey)}
        : {registration_hash: state.registration_hash});
      localStorage.removeItem(deviceKey);
      pushActive = false;
      if (ours && canPush()) await (await installedWorker.pushManager.getSubscription())?.unsubscribe();
      ctx.toast('알림 등록을 해제했습니다.');
    });
  };
  test.onclick = () => action(async () => {
    message.textContent = '약 7초 뒤 발송을 시도합니다. 지금 화면을 잠그세요.';
    await ctx.post(base + 'test', {registration_id: localStorage.getItem(deviceKey)});
    ctx.toast('알림 서비스가 발송을 수락했습니다. 알림 센터를 확인하세요.');
  });
  foreground.onchange = async () => {
    if (foreground.checked && await Notification.requestPermission() !== 'granted') {
      ctx.toast(permissionHint);
      foreground.checked = false;
    }
    localStorage.setItem(foregroundKey, foreground.checked ? 'on' : 'off');
  };
  find('push-check').onclick = readStatus;
  window.addEventListener('printowl-ready', readStatus, {signal: ctx.signal});
  document.addEventListener('visibilitychange', () => { if (!document.hidden) readStatus(); }, {signal: ctx.signal});
  readStatus();
}

export function mountSettings(root, ctx) {
  root.append(document.getElementById('preferences').content.cloneNode(true));
  const find = id => root.querySelector('#' + id);
  find('install').hidden = standalone();
  find('install-button').hidden = !installPrompt;
  find('install-button').onclick = async () => {
    await installPrompt.prompt();
    installPrompt = null;
    find('install-button').hidden = true;
  };
  serverPreferences(find, ctx);
  pushPreferences(find, ctx);
  ctx.get('/api/v1/ntfy/status').then(status => {
    find('ntfy').textContent = status.configured ? 'ntfy 설정됨' : 'ntfy 미설정';
    find('ntfy-test').hidden = !status.configured;
  }).catch(error => { find('ntfy').textContent = error.message; });
  find('ntfy-test').onclick = async event => {
    const button = event.currentTarget;
    button.disabled = true;
    try {
      const result = await ctx.post('/api/v1/ntfy/test', {});
      ctx.toast(result.accepted ? 'ntfy 발송 수락 · 수신을 확인하세요.' : 'ntfy 발송 미확인');
    } catch (error) { ctx.toast(error.message); }
    finally { button.disabled = false; }
  };
}
