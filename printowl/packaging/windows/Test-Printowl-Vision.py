"""Time one real camera frame with the installed Boot Camp Vision model."""

import hashlib
from http import client
import json
import os
from pathlib import Path
import re
import sys


DASHBOARD_PORT = 8765
OLLAMA_PORT = 11434
PROBE_TIMEOUT = 180
MAX_JSON_BYTES = 128 * 1024


class ProbeError(Exception):
    """A diagnostic prerequisite or loopback request failed."""


def fetch(port, path, limit):
    connection = client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        connection.request("GET", path)
        with connection.getresponse() as response:
            body = response.read(limit + 1) if response.status == 200 else b""
            return response.status, body
    except (OSError, client.HTTPException) as error:
        raise ProbeError(f"Loopback port {port} did not respond ({type(error).__name__}).") from None
    finally:
        connection.close()


def fetch_json(port, path):
    status, body = fetch(port, path, MAX_JSON_BYTES)
    if status != 200:
        raise ProbeError(f"{path} returned HTTP {status} on loopback port {port}.")
    if len(body) <= MAX_JSON_BYTES:
        try:
            data = json.loads(body)
            if isinstance(data, dict):
                return data
        except ValueError:
            pass
    raise ProbeError(f"Invalid response from {path} on loopback port {port}.")


def current_frame(max_frame_bytes):
    for _ in range(3):
        camera = fetch_json(DASHBOARD_PORT, "/api/camera")
        frame_id = camera.get("frame_id")
        if (camera.get("fresh") is not True or not isinstance(frame_id, str)
                or not re.fullmatch(r"[0-9a-f]{64}", frame_id)):
            raise ProbeError("No fresh P1S camera frame at printowl.")
        if camera.get("vision", {}).get("busy"):
            raise ProbeError("printowl is already using Vision. Wait for the current analysis to finish.")
        status, jpeg = fetch(DASHBOARD_PORT, f"/camera/frame.jpg?frame={frame_id}", max_frame_bytes)
        if status == 404:
            continue  # A newer frame may arrive between the two requests.
        if status != 200 or len(jpeg) > max_frame_bytes or hashlib.sha256(jpeg).hexdigest() != frame_id:
            raise ProbeError("Frame download or SHA-256 check failed.")
        return camera["received_at"], jpeg
    raise ProbeError("The P1S frame changed before download. Run the test once more.")


def run(analyze, model, max_frame_bytes):
    link = fetch_json(DASHBOARD_PORT, "/api/live-link")["snapshot"]
    raw_state = (link.get("values", {}).get("raw_state") or {}).get("value")
    if link.get("freshness") != "fresh" or raw_state not in {"IDLE", "FINISH", "FAILED"}:
        raise ProbeError("Run this test when the P1S dashboard shows a fresh idle or finished job.")

    version = fetch_json(OLLAMA_PORT, "/api/version").get("version")
    models = fetch_json(OLLAMA_PORT, "/api/ps").get("models", [])
    loaded = any(entry.get("name") == model or entry.get("model") == model for entry in models)
    stamp, jpeg = current_frame(max_frame_bytes)
    print(f"Ollama {version} | {model} | model resident before test: {loaded}", flush=True)
    print(f"Analyzing P1S frame received at {stamp} | up to {PROBE_TIMEOUT} seconds", flush=True)
    result = analyze(jpeg, timeout=PROBE_TIMEOUT)
    print(json.dumps({key: result[key] for key in ("elapsed_ms", "finding", "quality", "observation", "error")},
                     ensure_ascii=True), flush=True)
    return 1 if result["error"] else 0


def main():
    if sys.platform != "win32":
        print("Run this on Boot Camp Windows with printowl's installed Python.", file=sys.stderr)
        return 1
    root = Path(os.environ["ProgramData"]) / "printowl"
    app = root / "app"
    if not (app / "guardian" / "local_vision.py").is_file():
        print("The installed printowl analyzer could not be found.", file=sys.stderr)
        return 1
    sys.path.insert(0, str(app))
    from guardian.local_vision import MAX_FRAME_BYTES, MODEL, analyze_frame

    try:
        return run(analyze_frame, MODEL, MAX_FRAME_BYTES)
    except ProbeError as error:
        print(str(error), file=sys.stderr)
        return 1
    except (KeyError, AttributeError, TypeError):
        print("The installed printowl or Ollama returned unexpected diagnostic data.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
