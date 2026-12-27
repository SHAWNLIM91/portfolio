"""Dashboard rendered in the Mac app and browser on the owner-only server."""

import base64
import hashlib
from html import escape
from importlib.resources import files

from guardian import supply_panel, failure_panel
from guardian.store import MAINTENANCE_FIELDS, MAINTENANCE_KINDS, MAINTENANCE_PARTS


_TABS = (
    ("print", "▣", "출력"),
    ("dashboard", "▦", "대시보드"),
    ("preflight", "✓", "출력 전 점검"),
    ("jobs", "◷", "작업 기록"),
    ("materials", "◎", "필라멘트"),
    ("maintenance", "◇", "정비"),
    ("settings", "⚙", "설정"),
)
_BRAND_ICON = files("guardian").joinpath("fixtures", "ui", "pictogram.svg").read_text(encoding="utf-8")
_NAV = "".join(f'<a href="#{key}"><span aria-hidden="true">{icon}</span>{label}</a>' for key, icon, label in _TABS)
_PART_CHOICES = "".join(f'<option value="{escape(value)}"></option>' for value in MAINTENANCE_PARTS)
_KIND_CHOICES = "".join(f'<option>{escape(value)}</option>' for value in MAINTENANCE_KINDS)


_STYLE = supply_panel.STYLE + """
:root { color-scheme: dark; font: 16px/1.5 system-ui, sans-serif; color: #f6f4fa; --muted: #c2bfc9; --accent: #d4afff; --border: #4b4951; --panel: #2e2e31; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; background: radial-gradient(ellipse at top, #313136, #1e1e20 78%); }
[hidden] { display: none !important; }
.layout { display: grid; grid-template-columns: 12rem minmax(0, 1fr); min-height: 100vh; }
.rail { padding: 1.5rem .85rem; background: #262628; border-right: 1px solid #3d3c42; }
.brand { display: flex; gap: .65rem; align-items: center; margin: 0 .45rem 1.75rem; font-size: 1.4rem; font-weight: 760; letter-spacing: -.04em; }
.brand-icon { width: 2.25rem; height: 2.25rem; }
.brand-icon svg { width: 100%; height: 100%; display: block; }
.mobile-app { display:inline-block; padding:.6rem; color:var(--accent); font-size:.87rem; }
nav { display: grid; gap: .3rem; }
nav a { display: flex; gap: .65rem; align-items: center; padding: .65rem .7rem; border-radius: .6rem; color: var(--muted); text-decoration: none; white-space: nowrap; font-weight: 600; }
nav a:hover { background: #333236; color: #fff; }
nav a[aria-current] { background: #382b43; color: var(--accent); }
nav a span { width: 1.4rem; text-align: center; }
main { min-width: 0; width: min(100%, 79rem); margin-inline: auto; padding: clamp(1rem, 3vw, 2.5rem); }
#printer-picker { width: auto; max-width: min(100%, 24rem); border-color: #8563ab; color: #e4cbff; }
header { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: center; gap: .75rem; margin-bottom: 1.2rem; }
h1, h2, p { margin: 0; }
h1 { font-size: clamp(1.6rem, 3vw, 2rem); letter-spacing: -.05em; }
h2 { font-size: 1.04rem; overflow-wrap: anywhere; }
section { padding: 1rem 1.15rem; border-radius: .85rem; border: 1px solid var(--border); background: var(--panel); min-width: 0; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 18rem), 1fr)); gap: .9rem; align-items: start; }
.stack { display: grid; gap: .75rem; }
.print-grid { display: grid; grid-template-columns: minmax(0, 1.25fr) minmax(0, 1fr); gap: 1rem; align-items: start; }
.card-heading, .toolbar, .page-controls { display: flex; align-items: center; gap: .55rem; flex-wrap: wrap; }
.card-heading, .page-controls { justify-content: space-between; }
.toolbar:not(:empty), .page-controls { margin-bottom: .9rem; }
.status { color: var(--muted); font-size: .85rem; overflow-wrap: anywhere; }
.status:not(:empty) { margin: .4rem 0; }
.status[data-tone="ok"] { color: var(--accent); }
.status[data-tone="warn"], .status[data-tone="bad"] { color: #ffc789; }
.card-state { background: #252427; border-radius: 99px; padding: .18rem .6rem; }
.card-state[data-tone="ok"] { background: #392b47; color: var(--accent); }
.notice { color: var(--muted); font-size: .9rem; margin: 0 0 .9rem; }
.notice:empty { display: none; }
.detail { display: grid; grid-template-columns: minmax(5.5rem, max-content) minmax(0, 1fr); gap: 0 1rem; margin: .55rem 0 0; }
.detail dt, .detail dd { padding: .34rem 0; border-top: 1px solid #46454a; overflow-wrap: anywhere; }
.detail dt { color: var(--muted); }
.detail dd { margin: 0; }
.detail:empty { display: none; }
.notes { color: var(--muted); font-size: .9rem; margin-top: .5rem; }
.notes p + p { margin-top: .28rem; }
button, input, select { font: inherit; border: 1px solid var(--border); border-radius: .45rem; background: #242327; color: inherit; }
button { padding: .45rem .72rem; cursor: pointer; }
button:hover, button[aria-current] { border-color: #a169e3; color: var(--accent); }
button:disabled { opacity: .5; cursor: default; }
.primary { background: #51356d; border-color: #b179ec; }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 3px; }
form { margin-top: .65rem; }
fieldset { border: 0; margin: 0; padding: 0; min-inline-size: 0; }
.fields { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 8.5rem), 1fr)); gap: .6rem; margin-bottom: .75rem; }
.fields label { display: grid; gap: .25rem; color: var(--muted); font-size: .88rem; }
input, select { width: 100%; padding: .45rem .55rem; }
.row-action { margin: .15rem 0 .16rem .5rem; font-size: .78rem; padding: .12rem .4rem; }
#months { margin-bottom: .9rem; }
#months:empty { display: none; }
#hours-card, #record-entry, #spool-entry { margin: 0 0 .9rem; }
#percentage { font-size: 3rem; font-weight: 740; margin-top: .15rem; letter-spacing: -.055em; }
progress { width: 100%; height: .65rem; display: block; margin: .2rem 0 .65rem; accent-color: #9c59ff; }
#camera { padding: 0; overflow: hidden; }
#camera h2, #camera-status { margin: .72rem 1.15rem; }
#frame { width: 100%; aspect-ratio: 16 / 9; object-fit: contain; display: block; background: #151517; }
#vision p { margin-top: .4rem; }
#vision.alert { border-color: #be96ff; background: #322440; }
#normal-review { margin-top: .65rem; }
#review-photo { width: 100%; border-radius: .6rem; display: block; }
#vision-cycle { font-variant-numeric: tabular-nums; font-weight: 650; color: var(--accent); }
@media (max-width: 850px) { .print-grid { grid-template-columns: 1fr; } }
@media (max-width: 650px) {
  .layout { grid-template-columns: minmax(0, 1fr); }
  .rail { min-width: 0; padding: .65rem 1rem; border-right: 0; border-bottom: 1px solid #3d3c42; }
  .brand { margin: 0 0 .5rem; }
  nav { display: flex; overflow: auto; padding: .2rem; }
  nav a { gap: .3rem; padding: .35rem .5rem; font-size: .88rem; }
}
"""

_SCRIPT = supply_panel.SCRIPT + """
const byID = id => document.getElementById(id);
const progress = byID('progress');
const links = Array.from(document.querySelectorAll('nav a'));
const labels = new Map(links.map(link => [link.hash.slice(1), link.lastChild.textContent.trim()]));
const frameHoldMs = 8000;
let image = byID('frame');
let frameId = null;
let frameURL = null;
let frameReceivedAt = null;
let frameShownAt = 0;
let frameExpiry = null;
let section = 'print';
let loadNumber = 0;
let selectedMonth = null;
let selectedPage = 1;
let baseline = null;
let totalHours = null;
let spoolRequest = null;
let recordRequest = null;
let recordDraft = null;
let alertID = null;
let reviewID = null;

const printerBase = location.pathname.slice(0, -1);
const currentPrinter = printerBase.split('/')[2] || 'main';
const printerPicker = byID('printer-picker');
const validPrinter = /^(main|p1s-[a-f0-9]{16})$/;
const printerStates = {PRINTING:'출력 중', IDLE:'대기', PAUSED:'일시정지', COMPLETED:'완료', FAILED:'실패', CANCELED:'취소'};
let roster = '';
async function refreshPrinters() {
  try {
    const response = await fetch('/api/v1/printers', {cache: 'no-store', signal: AbortSignal.timeout(6000)});
    if (!response.ok) return;
    const {printers} = await response.json();
    if (!Array.isArray(printers) || printers[0]?.id !== 'main' || !printers.every(p => validPrinter.test(p.id))) return;
    const next = JSON.stringify(printers);
    if (roster === next) return;
    const options = printers.map(p => {
      const state = printerStates[p.state] || '수신 대기';
      const pct = p.progress_pct == null ? '' : ' ' + p.progress_pct + '%';
      return new Option((p.alert ? '경고 · ' : '') + p.name + ' · ' + state + pct, p.id);
    });
    if (!printers.some(p => p.id === currentPrinter)) {
      const gone = new Option('등록 해제됨 · 프린터 선택', currentPrinter);
      gone.disabled = true;
      options.unshift(gone);
      releaseFrame();
    }
    printerPicker.replaceChildren(...options);
    printerPicker.value = currentPrinter;
    printerPicker.hidden = options.length < 2;
    roster = next;
  } catch {
    // Keep the current printer selected through temporary network interruptions.
  } finally {
    setTimeout(refreshPrinters, 10000);
  }
}
printerPicker.addEventListener('change', () => {
  const id = printerPicker.value;
  if (validPrinter.test(id)) location.replace((id === 'main' ? '/' : '/p/' + id + '/') + location.hash);
});

async function json(path, data) {
  const options = {cache: 'no-store', signal: AbortSignal.timeout(data ? 12000 : 6000)};
  if (data) Object.assign(options, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)});
  const response = await fetch(printerBase + path, options);
  if (!response.ok) throw Object.assign(new Error('request failed'), {status: response.status});
  return response.json();
}

function text(tag, value, className) {
  const element = document.createElement(tag);
  element.textContent = value;
  if (className) element.className = className;
  return element;
}

function renderRows(container, rows, records) {
  container.replaceChildren(...rows.flatMap(({label, value, record_id}) => {
    const detail = text('dd', value);
    const record = records?.get(record_id);
    if (record) {
      const button = text('button', '수정', 'row-action');
      button.setAttribute('aria-label', `${record.part} · ${label} ${record.kind} 기록 수정`);
      button.addEventListener('click', () => openRecord(record));
      detail.append(button);
    }
    return [text('dt', label), detail];
  }));
}

function renderCard(card, records) {
  const panel = document.createElement('section');
  const heading = text('div', '', 'card-heading');
  heading.append(text('h2', card.title));
  if (card.status) {
    const badge = text('span', card.status, 'status card-state');
    badge.dataset.tone = card.tone || 'neutral';
    heading.append(badge);
  }
  panel.append(heading);
  if (card.rows?.length) {
    const rows = text('dl', '', 'detail');
    renderRows(rows, card.rows, records);
    panel.append(rows);
  }
  if (card.notes?.length) {
    const notes = text('div', '', 'notes');
    notes.append(...card.notes.map(note => text('p', note)));
    panel.append(notes);
  }
  return panel;
}

function cancelFrameExpiry() {
  clearTimeout(frameExpiry);
  frameExpiry = null;
}

function releaseFrame() {
  cancelFrameExpiry();
  image.hidden = true;
  image.removeAttribute('src');
  if (frameURL) URL.revokeObjectURL(frameURL);
  frameURL = null;
  frameId = null;
  frameReceivedAt = null;
}

function showPendingFrame() {
  const remaining = frameHoldMs - (performance.now() - frameShownAt);
  if (!frameURL || remaining <= 0) {
    releaseFrame();
    byID('camera-status').textContent = '카메라 프레임 갱신 중';
    return;
  }
  byID('camera-status').textContent = `마지막 수신 ${receipt(frameReceivedAt)} · 새 프레임 대기 중`;
  if (frameExpiry === null) {
    frameExpiry = setTimeout(() => {
      frameExpiry = null;
      showPendingFrame();
    }, Math.ceil(remaining));
  }
}

function receipt(value) {
  const date = new Date(value);
  return value && !Number.isNaN(date.valueOf()) ? date.toLocaleTimeString('ko-KR') : '미수신';
}

function renderStatus(print) {
  const status = { PRINTING: '출력 중', PAUSED: '일시정지', COMPLETED: '완료',
    IDLE: '대기', FAILED: '출력 실패', CANCELED: '취소됨' };
  byID('job').textContent = print.job_name || 'Bambu Lab P1S';
  byID('percentage').textContent = Number.isFinite(print.progress_pct) ? `${print.progress_pct}%` : '—';
  if (Number.isFinite(print.progress_pct)) progress.value = print.progress_pct;
  else progress.removeAttribute('value');
  const parts = [print.status_fresh ? status[print.job_state] || '상태 확인 중' : '상태 갱신 지연'];
  if (print.status_fresh && Number.isFinite(print.remaining_min)) parts.push(`남은 시간 ${print.remaining_min}분`);
  if (Number.isFinite(print.layer) && Number.isFinite(print.total_layers)) parts.push(`레이어 ${print.layer} / ${print.total_layers}`);
  parts.push(`마지막 수신 ${receipt(print.status_received_at)}`);
  byID('status').textContent = parts.join(' · ');
  const rows = [];
  const measure = (label, value, unit) => { if (Number.isFinite(value)) rows.push({label, value: `${value}${unit}`}); };
  if (print.status_fresh) {
    measure('노즐 온도', print.nozzle_c, ' °C');
    measure('베드 온도', print.bed_c, ' °C');
    const filament = print.filament;
    const supply = {ams: 'AMS', external: '외부 스풀', none: '미공급'}[filament?.source];
    if (supply) {
      const slot = filament.source === 'ams' && Number.isInteger(filament.ams_slot) ? ` 슬롯 ${filament.ams_slot + 1}` : '';
      rows.push({label: '필라멘트 공급', value: `${supply}${slot}${filament.material ? ` · ${filament.material}` : ''}`});
    }
    measure('목표 노즐 온도', print.print_settings?.nozzle_target_c, ' °C');
    measure('목표 베드 온도', print.print_settings?.bed_target_c, ' °C');
    measure('출력 속도', print.print_settings?.speed_pct, '%');
  }
  renderRows(byID('print-details'), rows);
}

let evidence = null;
function clearEvidence() {
  const photo = byID('review-photo');
  photo.hidden = true;
  photo.removeAttribute('src');
  if (evidence?.url) URL.revokeObjectURL(evidence.url);
  evidence = null;
}

async function showEvidence(incident) {
  if (incident && evidence?.incident === incident) return;
  clearEvidence();
  if (!incident) return;
  const current = {incident, url: null};
  evidence = current;
  const hint = byID('review-hint');
  hint.textContent = '경고 사진을 가져오는 중입니다.';
  try {
    const response = await fetch(printerBase + '/api/v1/vision/evidence/' + incident + '.jpg',
      {cache: 'no-store', signal: AbortSignal.timeout(4000)});
    if (!response.ok) throw new Error('unavailable');
    const blob = await response.blob();
    if (blob.type !== 'image/jpeg') throw new Error('invalid');
    if (evidence !== current) return;
    current.url = URL.createObjectURL(blob);
    const photo = byID('review-photo');
    photo.src = current.url;
    await photo.decode();
    if (evidence !== current) return;
    photo.hidden = false;
    hint.textContent = '경고 판독 사진 · 정상 확인 시 이 사진을 다음 로컬 판독의 정상 예시로 저장합니다.';
  } catch {
    if (evidence !== current) return;
    clearEvidence();
    hint.textContent = '경고 사진을 불러오지 못했습니다. 확인하기 전에 연결을 점검하세요.';
  }
}

function renderVision(vision) {
  const alert = vision.alert;
  const reviewedNormal = alert?.reviewed_normal === true;
  byID('vision').classList.toggle('alert', Boolean(alert) && !reviewedNormal);
  byID('vision-title').textContent = reviewedNormal ? '사용자가 정상으로 확인함' : alert?.title || '자동 비전 감시';
  const states = { monitoring: '카메라 프레임 감시 중', waiting: '감시할 출력 대기 중', analyzing: '프레임 판독 중',
    unavailable: '비전 감시 연결 확인 필요', disabled: '자동 감시 꺼짐' };
  byID('vision-detail').textContent = reviewedNormal ? '이 경고의 반복 알림을 종료했습니다.' : alert?.detail || (vision.observation ? `모델 소견 · ${vision.observation}` :
    states[vision.state] || '감시 상태 확인 중');
  const seconds = alert?.remaining_seconds;
  const left = Number.isInteger(seconds) && seconds > 0 ?
    ' · 30분까지 ' + Math.floor(seconds / 60) + '분 ' + String(seconds % 60).padStart(2,'0') + '초' : '';
  byID('vision-cycle').textContent = alert && !reviewedNormal && Number.isInteger(alert.sent_reminders) ?
    '알림 발송 ' + alert.sent_reminders + '/6' + left : '';
  byID('vision-notice').textContent = alert?.notice || '';
  const nextAlert = reviewedNormal ? null : (alert?.id ?? null);
  const pending = alert?.example === 'pending' && /^vision-loose-[0-9a-f]{24}$/.test(nextAlert);
  showEvidence(pending ? nextAlert : null);
  byID('review-hint').hidden = !pending;
  if (nextAlert !== alertID) byID('normal-status').textContent = '';
  alertID = nextAlert;
  if (reviewID !== alertID) reviewID = null;
  byID('normal-review').hidden = !alertID;
  byID('normal-confirmation').hidden = !reviewID;
}

async function renderCamera(camera) {
  if (!camera.fresh || !camera.frame_id) {
    releaseFrame();
    byID('camera-status').textContent = camera.status_label || '카메라 프레임 미수신';
    return;
  }
  if (camera.frame_id !== frameId) {
    showPendingFrame();
    const response = await fetch(printerBase + `/api/v1/frame.jpg?frame=${encodeURIComponent(camera.frame_id)}`,
      { cache: 'no-store', signal: AbortSignal.timeout(4000) });
    if (response.status === 401 || response.status === 403) {
      releaseFrame();
      byID('camera-status').textContent = '카메라 연결 끊김';
      return;
    }
    if (!response.ok) return;
    const nextURL = URL.createObjectURL(await response.blob());
    const nextImage = new Image();
    nextImage.id = image.id;
    nextImage.alt = image.alt;
    nextImage.src = nextURL;
    try {
      await nextImage.decode();
    } catch (error) {
      URL.revokeObjectURL(nextURL);
      throw error;
    }
    if (section !== 'print') {
      URL.revokeObjectURL(nextURL);
      return;
    }
    image.replaceWith(nextImage);
    image = nextImage;
    if (frameURL) URL.revokeObjectURL(frameURL);
    frameURL = nextURL;
    frameId = camera.frame_id;
    frameReceivedAt = camera.received_at;
    frameShownAt = performance.now();
  }
  cancelFrameExpiry();
  byID('camera-status').textContent = `마지막 수신 ${receipt(camera.received_at)}`;
}

async function poll() {
  try {
    const data = await json('/api/v1/print');
    byID('network-hint').hidden = true;
    byID('connection').textContent = '원격 연결됨';
    byID('connection').dataset.tone = 'ok';
    renderStatus(data.print);
    renderVision(data.vision);
    if (section === 'print') {
      try {
        await renderCamera(data.print.camera);
      } catch {
        showPendingFrame();
      }
    }
  } catch (error) {
    const hint = byID('network-hint');
    hint.hidden = false;
    hint.textContent = ([401,403].includes(error.status)
      ? '접근 권한을 확인하세요. Tailscale에서 서버 소유자 계정으로 연결하세요.'
      : error.status ? '집 서버의 printowl 실행 상태와 접속 주소를 확인하세요.'
      : 'Mac의 인터넷과 Tailscale 연결을 켜고 집 서버가 온라인인지 확인하세요.') + ' 자동으로 재연결합니다.';
    releaseFrame();
    byID('connection').textContent = '원격 연결 끊김';
    byID('connection').dataset.tone = 'warn';
    byID('status').textContent = '마지막으로 확인한 출력 정보';
    byID('print-details').replaceChildren();
    byID('camera-status').textContent = '카메라 연결 끊김';
    byID('vision-title').textContent = '자동 비전 감시';
    byID('vision').classList.remove('alert');
    byID('vision-detail').textContent = '자동 감시 상태 미수신';
    byID('normal-review').hidden = true;
    byID('normal-confirmation').hidden = true;
    byID('normal-status').textContent = '';
    clearEvidence();
    byID('review-hint').hidden = true;
    byID('vision-cycle').textContent = '';
    byID('vision-notice').textContent = '';
    reviewID = alertID = null;
  } finally {
    setTimeout(poll, 2000);
  }
}

function monthLabel(month) {
  if (month === 'undated') return '날짜 없음';
  const [year, number] = month.split('-');
  return `${year}년 ${Number(number)}월`;
}

function renderMonths(data) {
  selectedMonth = data.selected_month || null;
  selectedPage = data.page || 1;
  const months = (data.months || []).map(month => {
    const button = text('button', monthLabel(month));
    if (month === selectedMonth) button.setAttribute('aria-current', 'true');
    button.addEventListener('click', () => { selectedMonth = month; selectedPage = 1; loadSection(); });
    return button;
  });
  byID('months').replaceChildren(...months);
  byID('page-controls').hidden = (data.page_count || 1) <= 1;
  byID('previous-page').disabled = selectedPage <= 1;
  byID('next-page').disabled = selectedPage >= data.page_count;
  byID('page-number').textContent = `${selectedPage} / ${data.page_count || 1}`;
}

async function settingsCards() {
  const [version, ntfy, apns] = await Promise.allSettled([
    json('/api/v1/version'), json('/api/v1/ntfy/status'), json('/api/v1/apns/status'),
  ]);
  const label = result => result.status !== 'fulfilled' ? '조회 불가' : result.value.configured ? '설정됨' : '미설정';
  return [
    {title: '서버 연결', rows: [{label: '주소', value: location.origin},
      {label: '서버 버전', value: version.value?.version || '조회 불가'}],
      notes: ['Mac 앱의 연결 메뉴에서 서버 주소를 변경할 수 있습니다.']},
    {title: 'iPhone 알림', rows: [{label: 'ntfy', value: label(ntfy)}, {label: '앱 푸시', value: label(apns)}]},
  ];
}

async function loadSection() {
  if (section === 'print') return;
  const serial = ++loadNumber;
  const target = section;
  const notice = byID('view-status');
  byID('supply-panel').replaceChildren();
  notice.textContent = '불러오는 중…';
  try {
    const query = target === 'jobs' && selectedMonth ? `?month=${encodeURIComponent(selectedMonth)}&page=${selectedPage}` : '';
    const data = target === 'settings' ? {cards: await settingsCards()} : await json(`/api/v1/views/${target}${query}`);
    if (serial !== loadNumber || target !== section) return;
    if (target === 'jobs') renderMonths(data);
    if (target === 'maintenance') {
      baseline = data.baseline ?? null;
      totalHours = data.usage_hours?.total_hours ?? baseline?.hours ?? null;
      byID('hours-card').hidden = !Object.hasOwn(data, 'baseline');
      byID('hours-edit').textContent = baseline ? '사용시간 수정' : '사용시간 등록';
      byID('record-entry').hidden = !Array.isArray(data.maintenance_records);
    }
    const records = new Map((data.maintenance_records || []).map(record => [record.id, record]));
    byID('cards').replaceChildren(...data.cards.map(card => renderCard(card, records)));
    notice.textContent = data.cards.length ? '' : '표시할 데이터가 없습니다.';
    if (target === 'materials' || target === 'maintenance') {
      try {
        const detail = await json('/api/v1/supplies/' + target);
        if (serial !== loadNumber || target !== section) return;
        renderSupplies(byID('supply-panel'), detail, target, async values => {
          await json('/api/v1/supplies', values);
          if (section === target && serial === loadNumber) {
            await loadSection();
            if (section === target && !notice.textContent) notice.textContent = '저장했습니다.';
          }
        });
      } catch {
        if (serial === loadNumber && target === section) notice.textContent = '추가 정보를 불러오지 못했습니다. 서버 버전과 연결을 확인하세요.';
      }
    }
  } catch {
    if (serial === loadNumber && target === section) notice.textContent = '조회하지 못했습니다. 새로고침으로 다시 시도하세요.';
  }
}

function navigate() {
  const hash = location.hash.slice(1);
  section = labels.has(hash) ? hash : 'print';
  ++loadNumber;
  for (const link of links) {
    if (link.hash === `#${section}`) link.setAttribute('aria-current', 'page');
    else link.removeAttribute('aria-current');
  }
  byID('section-title').textContent = labels.get(section);
  byID('print-panel').hidden = section !== 'print';
  byID('section-panel').hidden = section === 'print';
  byID('job-controls').hidden = section !== 'jobs';
  byID('spool-entry').hidden = section !== 'materials';
  byID('hours-card').hidden = true;
  byID('hours-form').hidden = true;
  byID('hours-status').textContent = '';
  byID('record-entry').hidden = true;
  closeRecord();
  byID('record-status').textContent = '';
  byID('cards').replaceChildren();
  if (section !== 'print') releaseFrame();
  loadSection();
}

const hoursForm = byID('hours-form');
byID('hours-edit').addEventListener('click', () => {
  if (byID('hours-fields').disabled) return;
  hoursForm.elements.hours.value = totalHours == null ? '' : totalHours;
  hoursForm.elements.as_of.value = new Date(Date.now() + 9 * 3600000).toISOString().slice(0, 10);
  hoursForm.elements.source.value = baseline?.source || '사용자 입력';
  hoursForm.hidden = false;
  byID('hours-status').textContent = '';
  hoursForm.elements.hours.focus();
});
byID('hours-cancel').addEventListener('click', () => { hoursForm.hidden = true; });
hoursForm.addEventListener('submit', async event => {
  event.preventDefault();
  const {hours, as_of, source} = hoursForm.elements;
  const data = {hours: hours.valueAsNumber, as_of: as_of.value, source: source.value.trim(), expected_id: baseline?.id ?? null};
  const status = byID('hours-status');
  if (!Number.isFinite(data.hours) || !data.source) { status.textContent = '사용시간과 출처를 확인해 주세요.'; return; }
  const fields = byID('hours-fields');
  fields.disabled = true;
  status.textContent = '저장 중…';
  try {
    await json('/api/v1/maintenance/hours', data);
    hoursForm.hidden = true;
    status.textContent = '사용시간을 저장했습니다.';
    if (section === 'maintenance') await loadSection();
  } catch (error) {
    if (error.status === 409) {
      hoursForm.hidden = true;
      status.textContent = '다른 화면에서 사용시간이 수정되었습니다. 최신 값을 확인한 뒤 다시 수정하세요.';
      if (section === 'maintenance') await loadSection();
    } else {
      status.textContent = '사용시간을 저장하지 못했습니다. 입력값과 서버 연결을 확인해 주세요.';
    }
  } finally {
    fields.disabled = false;
  }
});

const recordForm = byID('record-form');
const recordFields = recordForm.dataset.fields.split(',');
function closeRecord() {
  recordForm.hidden = true;
  byID('record-title').textContent = '부품별 정비';
}

function openRecord(record) {
  if (byID('record-fields').disabled) return;
  recordDraft = record;
  recordForm.reset();
  const kindInput = recordForm.elements.kind;
  kindInput.querySelector('[data-legacy]')?.remove();
  if (record) {
    if (!Array.from(kindInput.options).some(option => option.value === record.kind)) {
      const option = text('option', record.kind);
      option.dataset.legacy = 'true';
      kindInput.append(option);
    }
    for (const key of recordFields) recordForm.elements[key].value = record[key] ?? '';
  }
  byID('record-title').textContent = record ? '정비 기록 수정' : '정비 기록 추가';
  byID('record-status').textContent = '';
  recordForm.hidden = false;
  recordForm.elements.part.focus();
}

byID('record-add').addEventListener('click', () => openRecord(null));
byID('record-cancel').addEventListener('click', closeRecord);
recordForm.addEventListener('submit', async event => {
  event.preventDefault();
  const fields = Object.fromEntries(recordFields.map(key => [key, recordForm.elements[key].value.trim() || null]));
  if (fields.hours_at !== null) fields.hours_at = Number(fields.hours_at);
  else fields.hours_source = null;
  const status = byID('record-status');
  if (!fields.part || (!fields.performed_on && (fields.hours_at === null || fields.performed_time))) {
    status.textContent = '부품명과 작업일 또는 당시 사용시간을 입력하세요. 작업 시각에는 날짜가 필요합니다.';
    return;
  }
  const editing = recordDraft;
  let payload;
  if (editing) {
    const changes = Object.fromEntries(Object.entries(fields).filter(([key, value]) => value !== (editing[key] ?? null)));
    if (!Object.keys(changes).length) { status.textContent = '변경한 내용이 없습니다.'; return; }
    payload = {maintenance_id: editing.id, expected_revision: editing.revision, fields: changes};
  } else {
    const signature = JSON.stringify(fields);
    if (recordRequest?.signature !== signature) recordRequest = {signature, id: crypto.randomUUID()};
    payload = {request_id: recordRequest.id, fields};
  }
  const inputs = byID('record-fields');
  inputs.disabled = true;
  status.textContent = '저장 중…';
  try {
    await json(`/api/v1/maintenance/records${editing ? '/edit' : ''}`, payload);
    if (!editing) recordRequest = null;
    closeRecord();
    status.textContent = '정비 기록을 저장했습니다.';
    if (section === 'maintenance') await loadSection();
  } catch (error) {
    if (error.status === 409 && editing) {
      closeRecord();
      status.textContent = '다른 화면에서 이 기록이 수정되었습니다. 최신 기록을 확인한 뒤 다시 수정하세요.';
      if (section === 'maintenance') await loadSection();
    } else {
      status.textContent = '정비 기록을 저장하지 못했습니다. 입력값과 서버 연결을 확인해 주세요.';
    }
  } finally {
    inputs.disabled = false;
  }
});

const spoolForm = byID('spool-form');
spoolForm.addEventListener('submit', async event => {
  event.preventDefault();
  const values = {};
  for (const [key, raw] of new FormData(spoolForm)) {
    if (raw.trim()) values[key] = key === 'remaining_g' ? Number(raw) : raw.trim();
  }
  if (Object.hasOwn(values, 'remaining_g')) values.remaining_source = '사용자 입력';
  const status = byID('spool-status');
  if (!Object.keys(values).length) { status.textContent = '등록할 스풀 정보를 입력하세요.'; return; }
  const signature = JSON.stringify(values);
  if (spoolRequest?.signature !== signature) spoolRequest = {signature, id: crypto.randomUUID()};
  const fields = byID('spool-fields');
  fields.disabled = true;
  status.textContent = '저장 중…';
  try {
    await json('/api/v1/spools', {request_id: spoolRequest.id, fields: values});
    spoolRequest = null;
    spoolForm.reset();
    byID('spool-card').open = false;
    status.textContent = '스풀을 등록했습니다.';
    if (section === 'materials') await loadSection();
  } catch {
    status.textContent = '스풀을 등록하지 못했습니다. 입력값과 서버 연결을 확인해 주세요.';
  } finally {
    fields.disabled = false;
  }
});

byID('normal-review').addEventListener('click', () => {
  reviewID = alertID;
  byID('normal-confirmation').hidden = !reviewID;
});
byID('normal-cancel').addEventListener('click', () => {
  reviewID = null;
  byID('normal-confirmation').hidden = true;
});
byID('normal-confirm').addEventListener('click', async event => {
  if (!reviewID || reviewID !== alertID) return;
  const button = event.currentTarget;
  button.disabled = true;
  try {
    await json('/api/v1/vision/normal', {incident_id: reviewID});
    if (!reviewID || reviewID !== alertID) return;
    renderVision({alert: {reviewed_normal: true}});
    byID('normal-status').textContent = '정상 확인을 저장했습니다.';
  } catch {
    byID('normal-status').textContent = '정상 확인을 저장하지 못했습니다.';
  } finally {
    button.disabled = false;
  }
});

byID('previous-page').addEventListener('click', () => { selectedPage -= 1; loadSection(); });
byID('next-page').addEventListener('click', () => { selectedPage += 1; loadSection(); });
window.addEventListener('hashchange', navigate);
refreshPrinters();
navigate();
poll();
"""

_SCRIPT += failure_panel.REMOTE
_PAGE = f"""<!doctype html>
<html lang="ko">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>printowl</title>
<style>{_STYLE}</style>
<body>
<div class="layout">
<aside class="rail">
  <div class="brand"><span class="brand-icon" aria-hidden="true">{_BRAND_ICON}</span>printowl</div>
  <nav aria-label="주 메뉴">{_NAV}</nav>
  <a href="/app/" class="mobile-app">홈 화면용 웹앱 열기</a>
</aside>
<main>
  <header><h1 id="section-title">출력</h1><select id="printer-picker" aria-label="프린터 선택" hidden></select><p id="connection" class="status card-state" role="status">연결 확인 중</p></header>
  <p id="network-hint" role="alert" hidden></p>
  <div id="print-panel" class="print-grid">
    <section id="camera"><h2>P1S 카메라</h2><img id="frame" alt="P1S 카메라의 최신 프레임" hidden><p id="camera-status" class="status">카메라 확인 중</p>{failure_panel.HTML}</section>
    <div class="stack">
      <section aria-label="출력 상태">
        <h2 id="job">Bambu Lab P1S</h2><p id="percentage">—</p>
        <progress id="progress" aria-label="출력 진행률" max="100"></progress><p id="status" class="status">상태 확인 중</p>
        <dl class="detail" id="print-details"></dl>
      </section>
      <section id="vision"><h2 id="vision-title">자동 비전 감시</h2><p id="vision-detail" class="status">감시 상태 확인 중</p>
        <p class="status">비전이 엉킴을 놓칠 수 있습니다. 카메라로도 확인하세요.</p>
        <p id="vision-cycle"></p><p class="status" id="vision-notice"></p>
        <img hidden id="review-photo" alt="경고를 확정한 사진">
        <p hidden class="status" id="review-hint">경고 판독 사진 · 정상 확인 시 이 사진을 다음 로컬 판독의 정상 예시로 저장합니다.</p>
        <button id="normal-review" type="button" hidden>정상으로 표시</button>
        <div id="normal-confirmation" hidden><p class="status">이 경고의 반복 알림을 종료할까요?</p>
          <button id="normal-confirm" class="primary" type="button">정상 확인</button>
          <button id="normal-cancel" type="button">취소</button></div>
        <p id="normal-status" class="status" role="status"></p>
      </section>
    </div>
  </div>
  <div id="section-panel" hidden>
    <p id="view-status" class="notice" role="status"></p>
    <div id="job-controls" hidden>
      <div id="months" class="toolbar" role="group" aria-label="작업 월 선택"></div>
      <div id="page-controls" class="page-controls" hidden>
        <button id="previous-page" type="button">이전 기록</button><span id="page-number" class="status"></span>
        <button id="next-page" type="button">다음 기록</button>
      </div>
    </div>
    <section id="hours-card" hidden>
      <div class="card-heading"><h2>사용시간 기준값</h2><button class="primary" id="hours-edit" type="button">사용시간 등록</button></div>
      <form id="hours-form" hidden><fieldset id="hours-fields">
        <div class="fields">
          <label>현재 누적 사용시간 (시간)<input name="hours" type="number" min="0" step="any" required></label>
          <label>기준일<input name="as_of" type="date" required></label>
          <label>출처<input name="source" type="text" maxlength="120" required></label>
        </div>
        <div class="card-heading"><button id="hours-cancel" type="button">취소</button><button class="primary" type="submit">저장</button></div>
      </fieldset></form>
      <p id="hours-status" class="status" role="status"></p>
    </section>
    <section id="record-entry" hidden>
      <div class="card-heading"><h2 id="record-title">부품별 정비</h2><button id="record-add" class="primary" type="button">기록 추가</button></div>
      <form id="record-form" data-fields="{','.join(MAINTENANCE_FIELDS)}" hidden><fieldset id="record-fields">
        <div class="fields">
          <label>부품명<input name="part" list="maintenance-parts" maxlength="120" required></label>
          <datalist id="maintenance-parts">{_PART_CHOICES}</datalist>
          <label>유형<select name="kind">{_KIND_CHOICES}</select></label>
          <label>작업일<input name="performed_on" type="date"></label>
          <label>작업 시각<input name="performed_time" type="time"></label>
          <label>당시 사용시간 (시간)<input name="hours_at" type="number" min="0" step="any"></label>
          <label>시간 출처<input name="hours_source" maxlength="120"></label>
          <label>관련 사건<input name="related_incident_id" maxlength="120"></label>
          <label>메모<input name="note" maxlength="600"></label>
        </div>
        <div class="card-heading"><button id="record-cancel" type="button">취소</button><button class="primary" type="submit">저장</button></div>
      </fieldset></form>
      <p id="record-status" class="status" role="status"></p>
    </section>
    <section id="spool-entry" hidden><details id="spool-card"><summary>스풀 등록</summary>
      <form id="spool-form"><fieldset id="spool-fields">
        <div class="fields">
          <label>제조사<input name="maker" maxlength="120"></label>
          <label>제품<input name="product" maxlength="120"></label>
          <label>재질<input name="material" maxlength="120"></label>
          <label>색상<input name="color" maxlength="120"></label>
          <label>잔량 (g)<input name="remaining_g" type="number" min="0" step="any"></label>
          <label>개봉일<input name="opened_on" type="date"></label>
          <label>마지막 건조일<input name="last_dried_on" type="date"></label>
          <label>보관<input name="storage" maxlength="120"></label>
          <label>메모<input name="note" maxlength="600"></label>
        </div>
        <button class="primary" type="submit">스풀 저장</button>
      </fieldset></form>
    </details><p id="spool-status" class="status" role="status"></p></section>
    <div id="supply-panel"></div>
    <div id="cards" class="grid" aria-label="섹션 조회 결과"></div>
  </div>
</main>
</div>
<script>{_SCRIPT}</script>
</body>
</html>
""".encode("utf-8")


def _csp_hash(value):
    return base64.b64encode(hashlib.sha256(value.encode("utf-8")).digest()).decode("ascii")


_CSP = (
    "default-src 'none'; frame-ancestors 'none'; form-action 'none'; base-uri 'none'; "
    f"style-src 'sha256-{_csp_hash(_STYLE)}'; script-src 'sha256-{_csp_hash(_SCRIPT)}'; "
    "connect-src 'self'; img-src blob:"
)
