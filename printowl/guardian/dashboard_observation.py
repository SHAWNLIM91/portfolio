"""The outdoor weather and read-only camera panels."""

from html import escape

from guardian.weather import SOURCE_URL
from print_guardian import timestamp


def local_time(value):
    stamp = timestamp(value)
    return stamp.astimezone().strftime("%m/%d %H:%M:%S") if stamp else "—"


def weather_readings(observation):
    fields = (("기온", "temperature_c", "°C"), ("상대습도", "humidity_pct", "%"),
              ("강수량", "precipitation_mm", "mm"))
    readings = []
    for label, key, unit in fields:
        reading = observation.get(key)
        value = "—" if reading is None else f"{reading:g} {unit}"
        readings.append(f"<div class='job-stat'><dt>{label}</dt><dd>{value}</dd></div>")
    return "<dl class='job-stats outdoor-readings'>" + "".join(readings) + "</dl>"


def weather_metadata(observation):
    interval = observation.get("interval_s")
    precipitation_note = f" · 강수량은 {interval // 60}분 누적" if interval else ""
    return (f"<p class='note'>유효 시각 {local_time(observation['valid_at'])} · "
            f"조회 {local_time(observation['fetched_at'])}{precipitation_note}</p>")


def render_weather(snapshot, settings_url, context, job=None):
    state = snapshot["state"]
    location = snapshot.get("location")
    observation = snapshot.get("observation")
    label, tone = {"unconfigured": ("지역 미등록", "neutral"), "fresh": ("최신 모델값", "ok"),
                   "stale": ("마지막 조회값", "warn"), "unavailable": ("조회 불가", "bad")}[state]
    body = "<p class='note'>설정에서 설치 지역을 등록하면 이 화면에서 외기를 조회합니다.</p>"
    if location:
        body = f"<p>{escape(location['label'])} · <a href='{escape(SOURCE_URL)}'>Open-Meteo</a></p>"
    if observation:
        body += weather_readings(observation) + weather_metadata(observation)
    elif location:
        body += "<p class='note'>표시할 외기 모델값이 없습니다.</p>"
    if snapshot.get("error"):
        body += "<p class='note'>기상 서비스에서 최신 값을 가져오지 못했습니다.</p>"
    if state == "fresh" and job:
        body += ("<form class='observation-action' method='post' action='/weather/record'>" + context
                 + f"<input type='hidden' name='job_key' value='{escape(job['job_key'])}'>"
                 + f"<input type='hidden' name='fetched_at' value='{escape(observation['fetched_at'])}'>"
                 + "<button type='submit'>이 값을 작업에 기록</button></form>")
    return (f"<section class='panel'><div class='panel-heading'><h2 class='panel-title'>외기 모델값</h2>"
            f"<span class='status-pill tone-{tone}'>{label}</span></div>{body}"
            f"<p class='panel-footer'><a href='{escape(settings_url)}'>외기 지역 설정</a></p></section>")


def weather_settings(location, context):
    location = location or {}
    label = escape(location.get("label", ""))
    lat = escape(str(location.get("latitude", "")))
    lon = escape(str(location.get("longitude", "")))
    remove = ("<form method='post' action='/weather/clear'>" + context
              + "<button class='sec' type='submit'>지역 등록 해제</button></form>") if location else ""
    return ("<section class='wide' id='weather-location'><h2>외기 지역</h2>"
            "<p class='note'>설치 지역의 외기 모델값을 조회할 때 반올림한 좌표를 Open-Meteo에 보냅니다.</p>"
            "<form class='inline' method='post' action='/weather/location'>" + context
            + f"<label>지역 이름<input name='label' value='{label}' maxlength='80' placeholder='예: 서울 서초구' required></label>"
            + f"<label>위도<input type='number' name='latitude' value='{lat}' min='-90' max='90' step='any' required></label>"
            + f"<label>경도<input type='number' name='longitude' value='{lon}' min='-180' max='180' step='any' required></label>"
            + "<div><button type='submit'>지역 저장</button></div></form>" + remove + "</section>")


def camera_panel(snapshot, vision, context):
    frame_id = snapshot.get("frame_id") if snapshot.get("fresh") else None
    image = (f"src='/camera/frame.jpg?frame={escape(frame_id)}' data-frame='{escape(frame_id)}'"
             if frame_id else "hidden")
    tone = "ok" if frame_id else "neutral"
    label = escape(snapshot["status_label"])
    receipt = ("Mac 수신 " + local_time(snapshot.get("received_at"))) if snapshot.get("received_at") else ""
    source = escape(snapshot["detail"])
    disabled = " disabled" if not frame_id or vision.get("busy") else ""
    return ("<section class='panel camera-panel' id='camera-panel'><div class='panel-heading'>"
            f"<h2 class='panel-title'>P1S 카메라</h2><span class='status-pill tone-{tone}' id='camera-status'>{label}</span></div>"
            f"<img id='camera-image' alt='P1S 내부 카메라 프레임' {image}>"
            f"<p id='camera-receipt' class='note'>{escape(receipt)}</p><p class='note' id='camera-source'>{source}</p>"
            "<div class='observation-action'><form method='post' action='/camera/vision'>" + context
            + f"<button type='submit' id='vision-start'{disabled}>최신 프레임 Vision 테스트</button></form>"
            "<p class='note'>최신 프레임 한 장에서 풀린 필라멘트를 판독합니다.</p>"
            f"<p class='note' id='vision-result' role='status'>{escape(vision['message'])}</p></div></section>")


CAMERA_POLL_SCRIPT = """<script>
(() => {
  const panel = document.getElementById('camera-panel');
  if (!panel || !window.fetch) return;
  let image = document.getElementById('camera-image');
  const status = document.getElementById('camera-status');
  const receipt = document.getElementById('camera-receipt');
  const source = document.getElementById('camera-source');
  const button = document.getElementById('vision-start');
  const result = document.getElementById('vision-result');
  let pending = false;
  let frameExpiry = 0;

  function clearFrame() {
    image.hidden = true;
    image.removeAttribute('src');
    delete image.dataset.frame;
  }

  async function replaceFrame(frame, signal) {
    if (signal.aborted) throw new Error('camera request expired');
    const replacement = new Image();
    signal.addEventListener('abort', () => replacement.removeAttribute('src'), {once: true});
    replacement.src = '/camera/frame.jpg?frame=' + encodeURIComponent(frame);
    await replacement.decode();
    replacement.id = image.id;
    replacement.alt = image.alt;
    replacement.dataset.frame = frame;
    image.replaceWith(replacement);
    image = replacement;
  }

  async function tick() {
    if (pending || document.hidden) return;
    pending = true;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);
    let failureLabel = '카메라 상태 조회 지연';
    try {
      const response = await fetch('/api/camera', {cache: 'no-store', signal: controller.signal});
      if (!response.ok) throw new Error('camera status');
      const data = await response.json();
      const nextFrame = data.fresh ? data.frame_id : null;
      if (nextFrame && (nextFrame !== image.dataset.frame || !image.naturalWidth)) {
        failureLabel = '카메라 프레임 갱신 지연';
        await replaceFrame(nextFrame, controller.signal);
      }
      if (!nextFrame) clearFrame();
      clearTimeout(frameExpiry);
      frameExpiry = 0;
      status.textContent = data.status_label;
      status.classList.toggle('tone-ok', Boolean(nextFrame));
      receipt.textContent = data.receipt;
      source.textContent = data.detail;
      button.disabled = !nextFrame || data.vision.busy;
      if (result.textContent !== data.vision.message) result.textContent = data.vision.message;
    } catch (error) {
      if (!frameExpiry && image.dataset.frame) frameExpiry = setTimeout(clearFrame, 6000);
      button.disabled = true;
      status.textContent = failureLabel;
      status.classList.remove('tone-ok');
    } finally {
      clearTimeout(timeout);
      pending = false;
    }
  }
  const initialImage = image;
  initialImage.addEventListener('error', () => { if (image === initialImage) clearFrame(); });
  if (initialImage.complete && !initialImage.naturalWidth && initialImage.dataset.frame) clearFrame();
  setInterval(tick, 2000);
  document.addEventListener('visibilitychange', tick);
  tick();
})();
</script>"""


OBSERVATION_CSS = """
.camera-panel { margin-top: 16px; }
.camera-panel img { display: block; width: 100%; max-width: 720px; border-radius: 9px; }
.observation-action { margin-top: 14px; }
.outdoor-readings { grid-template-columns: repeat(auto-fit, minmax(95px, 1fr)); }
"""
