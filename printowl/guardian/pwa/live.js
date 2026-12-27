const jobs = {
  PRINTING: '출력 중', PAUSED: '일시정지', COMPLETED: '출력 완료', IDLE: '대기 중',
  FAILED: '출력 실패', CANCELED: '출력 취소', CANCELLED: '출력 취소',
};
const sources = {mock: '모의', replay: '재생', live: '실기', 'live-lan': '실기 · LAN'};
const visionStates = {
  monitoring: '자동 감시 중', analyzing: '프레임 판독 중',
  unavailable: '감시 상태 확인 필요', disabled: '자동 감시 꺼짐',
};
const speedModes = {1: '저소음', 2: '표준', 3: '스포츠', 4: '최고속'};
const incidentID = /^vision-loose-[a-f0-9]{24}$/;
const receivedTime = new Intl.DateTimeFormat('ko-KR', {
  month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit', second: '2-digit', hourCycle: 'h23',
});

function receipt(value) {
  const time = Date.parse(value);
  return Number.isFinite(time) ? receivedTime.format(time) : '미수신';
}

function measurement(value, unit = '') {
  return Number.isFinite(value) ? Math.round(value * 10) / 10 + unit : '—';
}

function duration(minutes) {
  if (!Number.isFinite(minutes) || minutes < 0) return '—';
  if (minutes < 60) return Math.floor(minutes) + '분';
  return Math.floor(minutes / 60) + '시간 ' + Math.floor(minutes % 60) + '분';
}

function supplyLabel(filament) {
  if (filament?.source === 'external') return '외부 스풀';
  if (filament?.source === 'none') return '로드된 공급원 없음';
  if (filament?.source !== 'ams') return '미수신';
  if (!Number.isInteger(filament.ams_unit) || !Number.isInteger(filament.ams_slot)) return 'AMS · 슬롯 확인 필요';
  return 'AMS ' + filament.ams_unit + ' · 슬롯 ' + filament.ams_slot;
}

// Decode off-screen. A delayed or missing replacement never blanks a valid frame.
function photoSlot(element, alt, ctx) {
  let request;
  let displayedURL;

  function release() {
    element.replaceChildren();
    if (displayedURL) URL.revokeObjectURL(displayedURL);
    displayedURL = null;
  }

  function clear() {
    request?.abort();
    request = null;
    release();
  }

  async function load(path, onReady, onError, digest) {
    const controller = new AbortController();
    request = controller;
    const timeout = setTimeout(() => controller.abort(), 6000);
    let nextURL;
    try {
      const response = await fetch(ctx.url(path), {
        cache: 'no-store', redirect: 'error', signal: controller.signal, headers: {Accept: 'image/jpeg'},
      });
      if (!response.ok || response.headers.get('Content-Type')?.split(';')[0] !== 'image/jpeg') {
        throw new Error('JPEG 수신 실패');
      }
      const blob = await response.blob();
      if (!blob.size || blob.size > 2 * 1024 * 1024) throw new Error('사진 크기 오류');
      if (digest) {
        const hash = await crypto.subtle.digest('SHA-256', await blob.arrayBuffer());
        const hex = Array.from(new Uint8Array(hash), byte => byte.toString(16).padStart(2, '0')).join('');
        if (hex !== digest) throw new Error('프레임 불일치');
      }
      const image = new Image();
      image.alt = alt;
      nextURL = URL.createObjectURL(blob);
      image.src = nextURL;
      await image.decode();
      if (request !== controller || ctx.signal.aborted) return;
      if (controller.signal.aborted) throw new Error('사진 수신 지연');
      element.replaceChildren(image);
      if (displayedURL) URL.revokeObjectURL(displayedURL);
      displayedURL = nextURL;
      nextURL = null;
      onReady();
    } catch {
      if (request === controller && !ctx.signal.aborted) onError();
    } finally {
      clearTimeout(timeout);
      if (nextURL) URL.revokeObjectURL(nextURL);
      if (request === controller) request = null;
    }
  }

  return {clear, release, load, get busy() { return Boolean(request); }};
}

function cameraView(ui, ctx) {
  const frame = photoSlot(ui.frame, '마지막으로 수신한 P1S 카메라 영상', ctx);
  let displayed;
  let expired;
  let expiry;

  function status(message, receivedAt, current = false) {
    ui.cameraState.textContent = message;
    ui.cameraState.classList.toggle('live-active', current);
    ui.cameraTime.textContent = receivedAt ? '수신 ' + receipt(receivedAt) : '';
    ui.placeholder.hidden = Boolean(displayed);
    ui.placeholder.textContent = receivedAt ? '영상 갱신 대기 중' : '수신된 영상이 없습니다';
  }

  function clear() {
    clearTimeout(expiry);
    frame.clear();
    displayed = null;
  }

  function update(camera) {
    const id = camera?.frame_id;
    if (!camera?.fresh || camera.state !== 'receiving' || !/^[a-f0-9]{64}$/.test(id) ||
        !Number.isFinite(Date.parse(camera.received_at))) {
      clear();
      status(camera?.status_label || '카메라 수신 대기 중', camera?.received_at);
      return;
    }
    const key = id + '/' + camera.received_at;
    if (frame.busy || displayed?.key === key || expired === key) return;
    if (!displayed) status('프레임 불러오는 중');
    frame.load('/api/v1/frame.jpg?frame=' + id, () => {
      displayed = {key, receivedAt: camera.received_at};
      status('수신 중', displayed.receivedAt, true);
      clearTimeout(expiry);
      expiry = setTimeout(() => {
        expired = key;
        displayed = null;
        // Keep an in-flight replacement alive as the old image expires.
        frame.release();
        status('새 프레임 대기 중', camera.received_at);
      }, 12000);
    }, () => {
      status(displayed ? '새 프레임 대기 중' : '프레임 수신 실패', displayed?.receivedAt);
    }, id);
  }
  return {update, clear};
}

function reviewView(ui, ctx) {
  const evidence = photoSlot(ui.photo, '경고 발생 당시 판독 사진', ctx);
  let incident;
  let pendingPhoto;
  let confirmed;
  let submitting;

  function update(alert) {
    const id = alert?.id;
    const normal = alert?.reviewed_normal === true || (id && confirmed === id);
    const pending = !normal && alert?.example === 'pending' && incidentID.test(id);
    if (incident !== id || pendingPhoto !== pending || normal) {
      evidence.clear();
      ui.confirm.hidden = true;
      ui.error.textContent = '';
      ui.evidence.hidden = !pending;
      if (pending) {
        ui.caption.textContent = '경고 사진 불러오는 중';
        evidence.load('/api/v1/vision/evidence/' + id + '.jpg', () => {
          ui.caption.textContent = '경고 발생 당시 판독 사진';
        }, () => {
          ui.caption.textContent = '경고 사진을 받을 수 없습니다. 현재 영상을 확인하세요.';
        });
      }
    }
    incident = id;
    pendingPhoto = pending;
    ui.alert.hidden = !alert;
    if (!alert) return;
    ui.alert.classList.toggle('live-confirmed', Boolean(normal));
    const title = normal ? '사용자가 정상으로 확인함' : alert.title || '출력 경고';
    if (ui.alertTitle.textContent !== title) ui.alertTitle.textContent = title;
    ui.warning.hidden = Boolean(normal);
    ui.notice.textContent = alert.notice || '';
    if (normal) {
      ui.actions.hidden = true;
      if (!alert.reviewed_normal) ui.notice.textContent = '정상 확인을 저장했습니다.';
      return;
    }
    ui.detail.textContent = alert.detail || '';
    ui.detected.textContent = alert.received_at ? '판독 프레임 수신 ' + receipt(alert.received_at) : '';
    const counts = [];
    if (Number.isInteger(alert.sent_reminders)) counts.push('발송 수락 ' + alert.sent_reminders + '/6');
    if (Number.isInteger(alert.delivered_reminders)) counts.push('수신 확인 ' + alert.delivered_reminders + '/6');
    const channels = [];
    if (counts.length) channels.push('ntfy / APNs · ' + counts.join(' · '));
    if (Number.isInteger(alert.web_sent) && Number.isInteger(alert.web_received)) {
      channels.push('웹 푸시 · 발송 수락 ' + alert.web_sent + '/6 · 수신 확인 ' + alert.web_received + '/6');
    }
    ui.sends.textContent = channels.join('\n');
    const seconds = alert.remaining_seconds;
    ui.deadline.hidden = !(Number.isInteger(seconds) && seconds > 0 && !alert.pause_outcome);
    if (!ui.deadline.hidden) {
      ui.cycle.value = 1800 - seconds;
      const clock = [Math.floor(seconds / 60), seconds % 60].map(n => String(n).padStart(2, '0')).join(':');
      ui.countdown.textContent = '30분까지 ' + clock + ' · 5분 간격, 최대 6회';
    }
    if (!alert.notice && alert.pause_blockers?.includes('control_unverified')) {
      ui.notice.textContent = '자동 일시정지 꺼짐 · P1S 제어 확인 필요';
    }
    ui.actions.hidden = alert.reviewed_normal !== false || !incidentID.test(id);
    ui.review.hidden = !ui.confirm.hidden;
    ui.reason.textContent = pending
      ? '반복 알림을 종료하고 경고 사진 한 장을 집 서버에 정상 예시로 저장합니다.'
      : '이 경고의 반복 알림을 종료합니다.';
  }

  ui.review.onclick = () => {
    ui.review.hidden = true;
    ui.confirm.hidden = false;
    ui.cancel.focus();
  };
  ui.cancel.onclick = () => {
    ui.confirm.hidden = true;
    ui.review.hidden = false;
    ui.review.focus();
  };
  ui.save.onclick = async () => {
    if (!incident || submitting || ui.confirm.hidden || ui.actions.hidden) return;
    const id = incident;
    submitting = true;
    ui.save.disabled = ui.cancel.disabled = true;
    ui.error.textContent = '';
    try {
      const result = await ctx.post('/api/v1/vision/normal', {incident_id: id});
      if (ctx.signal.aborted || incident !== id) return;
      if (!result.accepted) throw new Error();
      confirmed = id;
      update({id});
      ctx.refresh();
    } catch (error) {
      if (ctx.signal.aborted || incident !== id) return;
      ui.error.textContent = error.status === 409
        ? '출력이나 경고가 바뀌었습니다. 최신 상태를 확인하세요.'
        : '저장 결과를 확인할 수 없습니다. 새로고침 후 확인하세요.';
      ui.confirm.hidden = true;
      ui.review.hidden = false;
      ctx.refresh();
    } finally {
      submitting = false;
      ui.save.disabled = ui.cancel.disabled = false;
    }
  };
  return {update, clear: evidence.clear};
}

function renderPrint(ui, print, current) {
  const active = current && ['PRINTING', 'PAUSED'].includes(print.job_state);
  const value = print.progress_pct;
  ui.job.textContent = print.job_name || 'Bambu Lab P1S';
  ui.source.textContent = sources[print.source] || '출처 미확인';
  ui.state.textContent = current ? jobs[print.job_state] || '상태 확인 중'
    : print.status_received_at ? '마지막 수신 상태 · 갱신 지연' : '상태 수신 대기 중';
  ui.state.classList.toggle('live-active', current && ['PRINTING', 'COMPLETED'].includes(print.job_state));
  ui.state.classList.toggle('live-paused', current && print.job_state === 'PAUSED');
  ui.state.classList.toggle('live-failed', current && print.job_state === 'FAILED');
  ui.print.classList.toggle('live-stale', !current);
  ui.percent.textContent = measurement(value, '%');
  ui.progress.hidden = !(Number.isFinite(value) && value >= 0 && value <= 100);
  if (!ui.progress.hidden) ui.progress.value = value;
  ui.progress.setAttribute('aria-label', current ? '출력 진행률' : '마지막 수신 진행률');
  ui.remaining.textContent = active ? duration(print.remaining_min) : '—';
  ui.layers.textContent = measurement(print.layer) + ' / ' + measurement(print.total_layers);
  ui.received.textContent = '상태 수신 ' + receipt(print.status_received_at);
  ui.temperatureTitle.textContent = !current && print.status_received_at ? '마지막 수신 온도' : '온도';
  ui.nozzle.textContent = measurement(print.nozzle_c, ' °C');
  ui.bed.textContent = measurement(print.bed_c, ' °C');
  ui.nozzleTarget.textContent = '목표 ' + measurement(print.nozzle_target_c, ' °C');
  ui.bedTarget.textContent = '목표 ' + measurement(print.bed_target_c, ' °C');
  ui.supply.hidden = !active;
  if (!active) return;
  const filament = print.filament;
  const settings = print.print_settings;
  ui.material.textContent = [supplyLabel(filament), filament?.material].filter(Boolean).join(' · ');
  ui.color.hidden = !/^[a-f0-9]{6}$/i.test(filament?.color_hex);
  if (!ui.color.hidden) {
    ui.hex.textContent = '#' + filament.color_hex;
    const brush = ui.swatch.getContext('2d');
    brush.fillStyle = ui.hex.textContent;
    brush.fillRect(0, 0, 16, 16);
  }
  ui.setpoints.textContent = '노즐 ' + measurement(settings?.nozzle_target_c, ' °C')
    + ' · 베드 ' + measurement(settings?.bed_target_c, ' °C');
  ui.speed.textContent = '속도 ' + (Number.isFinite(settings?.speed_pct)
    ? measurement(settings.speed_pct, '%') : speedModes[settings?.speed_mode] || '미수신');
}

export function mountAlert(root, ctx) {
  root.innerHTML = `
    <section class="live-alert" data-live="alert" hidden>
      <h2 data-live="alertTitle" role="status"></h2>
      <div data-live="warning">
        <p data-live="detail"></p>
        <p class="live-caption" data-live="detected"></p>
        <figure data-live="evidence" hidden>
          <div data-live="photo"></div>
          <figcaption class="live-caption" data-live="caption"></figcaption>
        </figure>
        <p data-live="sends"></p>
        <div data-live="deadline">
          <progress data-live="cycle" max="1800" aria-label="경고 발생 후 30분까지의 경과 시간"></progress>
          <p class="live-caption" data-live="countdown"></p>
        </div>
      </div>
      <p data-live="notice"></p>
      <div data-live="actions">
        <button type="button" data-live="review">정상으로 표시</button>
        <div data-live="confirm" hidden>
          <strong>이 경고를 정상으로 기록할까요?</strong>
          <p data-live="reason"></p>
          <div class="live-row">
            <button type="button" data-live="cancel">돌아가기</button>
            <button type="button" class="primary" data-live="save">정상으로 기록</button>
          </div>
        </div>
        <p role="alert" data-live="error"></p>
      </div>
    </section>`;
  const ui = {};
  for (const element of root.querySelectorAll('[data-live]')) ui[element.dataset.live] = element;
  const review = reviewView(ui, ctx);
  ctx.signal.addEventListener('abort', review.clear, {once: true});
  return review.update;
}

export function mountLive(root, ctx) {
  root.innerHTML = `
    <div class="live-view">
      <div class="live-column">
        <section class="live-camera">
          <div class="live-row"><h2>P1S 카메라</h2><span class="live-state" data-live="cameraState"></span></div>
          <div class="live-media">
            <div data-live="frame"></div>
            <span data-live="placeholder"></span>
          </div>
          <div class="live-row live-caption"><span data-live="source"></span><span data-live="cameraTime"></span></div>
        </section>

      </div>
      <div class="live-column">
        <section class="live-print" data-live="print">
          <div class="live-row"><h2 data-live="job"></h2><span class="live-state" data-live="state"></span></div>
          <div class="live-row live-metrics">
            <strong data-live="percent"></strong>
            <div><span>남은 시간</span><strong data-live="remaining"></strong></div>
          </div>
          <progress data-live="progress" max="100" hidden></progress>
          <div class="live-row live-caption"><span>레이어 <span data-live="layers"></span></span>
            <span data-live="received"></span></div>
        </section>
        <section>
          <div class="live-row"><h2>출력 감시</h2><span data-live="vision"></span></div>
          <p data-live="observation"></p>
          <p class="live-caption">비전이 엉킴을 놓칠 수 있어요. 카메라로도 확인하세요.</p>
        </section>
        <section>
          <h2 data-live="temperatureTitle"></h2>
          <div class="live-temperatures">
            <div>노즐<strong data-live="nozzle"></strong><small data-live="nozzleTarget"></small></div>
            <div>베드<strong data-live="bed"></strong><small data-live="bedTarget"></small></div>
          </div>
        </section>
        <section class="live-supply" data-live="supply" hidden>
          <h2>공급 중인 필라멘트</h2>
          <div class="live-row">
            <span data-live="material"></span>
            <span data-live="color"><canvas width="16" height="16" data-live="swatch"></canvas><span data-live="hex"></span></span>
          </div>
          <h2>P1S 출력 설정</h2>
          <p data-live="setpoints"></p>
          <p data-live="speed"></p>
          <p class="live-caption">슬라이서 필라멘트 프로필 미수신</p>
        </section>
      </div>
    </div>`;
  const ui = {};
  for (const element of root.querySelectorAll('[data-live]')) ui[element.dataset.live] = element;
  const camera = cameraView(ui, ctx);
  let previous = {};
  function update(snapshot) {
    if (ctx.signal.aborted) return;
    const print = snapshot?.print;
    const vision = snapshot?.vision;
    if (print) previous = print;
    renderPrint(ui, previous, print?.status_fresh === true);
    camera.update(print?.camera);
    ui.vision.textContent = vision ? visionStates[vision.state] || '자동 감시 대기 중' : '감시 상태 확인 불가';
    if (vision?.recording) ui.vision.textContent += ' · ' + vision.recording;
    ui.observation.textContent = vision?.observation ? '모델 소견 · ' + vision.observation : '';
  }
  function destroy() {
    camera.clear();
  }
  update(null);
  return {update, destroy};
}
