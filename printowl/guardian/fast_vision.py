"""Local candidate generation only. The normal Qwen evidence rules stay authoritative."""
from hashlib import sha256
from pathlib import Path
from time import monotonic

WEIGHTS = "0a6ebd8e30dbf6a450c50f9c0a5406f04ba7eb1c99fd5996e888c78bb383b9aa"


class Detector:
    def __init__(self, path):
        import cv2
        import numpy
        self.cv, self.np = cv2, numpy
        if sha256(Path(path).read_bytes()).hexdigest() != WEIGHTS:
            raise ValueError("invalid weights")
        cv2.setNumThreads(2)
        self.net = cv2.dnn.readNetFromONNX(str(path))

    def decode(self, jpeg):
        image = self.cv.imdecode(self.np.frombuffer(jpeg, self.np.uint8), self.cv.IMREAD_COLOR)
        gray = self.cv.cvtColor(self.cv.resize(image, (160, 90)), self.cv.COLOR_BGR2GRAY)
        return image, self.cv.GaussianBlur(gray, (5, 5), 0)

    def score(self, image):
        self.net.setInput(self.cv.dnn.blobFromImage(image, 1/255, (416, 416), swapRB=True))
        return float(self.net.forward("confs").max())

    def changed(self, base, prev, gray):
        # Only pixels changed at the same location twice. Ignore global lighting swings.
        diff = self.cv.absdiff
        mask = (diff(base, gray) > 36) & (diff(base, prev) > 36) & (diff(prev, gray) < 18)
        return .025 <= mask.mean() <= .45 and (diff(base, gray) > 36).mean() < .55


class Scout:
    def __init__(self, app, detector=None):
        self.app, self.detector = app, detector
        self.status = "loading"
        self.caution = None
        self.next_notice = 0
        self.reset()

    def reset(self):
        self.caution = None
        self.high = {}
        self.job = self.last = self.base = self.prev = None
        self.motion_at = self.model_at = self.cooldown = 0

    def step(self, now):
        sample = self.app._vision_sample()
        if not sample:
            self.reset()
            self.status = "waiting_layer" if self.app.link and self.app.link.active_print() else "ready"
            return
        job = (sample.job_key, sample.segment)
        if job != self.job:
            self.reset()
            self.next_notice = 0
            self.job = job
        if sample.frame_id == self.last or now < min(self.motion_at, self.model_at):
            return
        start = monotonic()
        image, gray = self.detector.decode(sample.jpeg)
        self.last = sample.frame_id
        changed = False
        if now >= self.motion_at:
            self.motion_at = now + 2
            if self.base is None or now - self.base_at >= 30 or now - self.prev_at > 6:
                self.base, self.base_at = gray, now
            else:
                changed = self.detector.changed(self.base, self.prev, gray)
            self.prev, self.prev_at = gray, now
        score = None
        if now >= self.model_at:
            self.model_at = now + 5
            score = self.detector.score(image)
        elapsed = round(1000*(monotonic()-start))
        current = self.app._vision_sample()
        if not current or (current.job_key, current.segment) != job:
            self.reset()
            return
        self.status = "running"
        if score is not None:
            if score < .50 or (self.high and now - max(self.high.values()) > 12):
                self.high.clear()
                self.caution = None
            if score >= .50:
                self.high = {k: v for k, v in self.high.items() if now-v <= 24}
                self.high[sample.frame_id] = now
                if len(self.high) >= 3 and now >= self.next_notice:
                    self.next_notice = now + 300
                    self.caution = (sha256(str((job, now)).encode()).hexdigest(), job, now)
        candidate = changed or (score is not None and score >= .10)
        if candidate and (now >= self.cooldown or (score is not None and score >= .10)):
            self.cooldown = now + (10 if score is not None and score >= .10 else 120)
            self.app.auto_vision.prioritize(sample, changed)
        if self.app.recorder and (score is not None or changed):
            text = ("지속 변화 " if changed else "") + (f"score={score:.3f}" if score is not None else "")
            self.app.recorder.report(sample, "candidate" if candidate else "scan", text, elapsed)

    def run(self, stop):
        while not stop.is_set():
            try:
                if self.detector is None:
                    self.detector = Detector(Path(__file__).resolve().parents[1] / "obico.onnx")
                self.step(monotonic())
            except Exception:
                self.status = "error"
                self.reset()
                stop.wait(15)
            stop.wait(.25)
