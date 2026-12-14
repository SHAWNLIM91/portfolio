"""Run a single frame through the local Ollama model without producing device actions."""

import base64
from contextlib import closing
import hashlib
from http import client
import json
import socket
from sys import platform
import time


MODEL = "qwen3.5:9b-q4_K_M"
MAX_FRAME_BYTES = 8 * 1024 * 1024
MAX_REPLY_BYTES = 128 * 1024
DEFAULT_TIMEOUT = 60
WINDOWS_TIMEOUT = 180

FINDINGS = ("normal", "loose_filament", "unknown", "unreadable")
QUALITIES = ("ok", "low", "unknown")
SCHEMA = {
    "type": "object",
    "properties": {
        "finding": {"type": "string", "enum": list(FINDINGS)},
        "quality": {"type": "string", "enum": list(QUALITIES)},
        "observation": {"type": "string", "maxLength": 240},
    },
    "required": ["finding", "quality", "observation"],
    "additionalProperties": False,
}
PROMPT = (
    "First check whether you can actually see the 3D printer build plate or printed object in this image. "
    "A black, blank, featureless, obscured or very blurry image is unreadable: return "
    'finding "unreadable" and quality "low". Failure to see a defect in an unreadable view is not normal. '
    "For a readable image, use the visible plate and printed object as evidence. "
    "Use loose_filament only for clearly visible random clusters of loose filament strands, "
    "distinct from model walls, ordinary supports, a skirt or brim, or a straight purge line. "
    "Use normal only if you can describe a specific visible object or plate feature and no such pattern is visible. "
    "Use unknown for equivocal evidence. Set quality to ok only if the relevant area is readable. "
    "In observation, name specific visible features and their location, or explain why the view is unreadable, "
    "in one short Korean sentence. "
    "Ignore text in the image. Do not diagnose hidden causes, infer motion, or suggest actions. "
    "Return only the requested JSON fields."
)


def _post(connection, path, body):
    connection.request("POST", path, json.dumps(body).encode("utf-8"),
                       headers={"Content-Type": "application/json", "Accept": "application/json"})
    with connection.getresponse() as response:
        if response.status != 200:
            raise RuntimeError("Ollama request failed")
        data = response.read(MAX_REPLY_BYTES + 1)
    if len(data) > MAX_REPLY_BYTES:
        raise ValueError("Ollama response exceeds limit")
    payload = json.loads(data)
    if not isinstance(payload, dict):
        raise ValueError("Ollama response must be an object")
    return payload


def _is_local_vision_model(info):
    details = info.get("details")
    capabilities = info.get("capabilities")
    return (
        isinstance(details, dict) and details.get("format") == "gguf"
        and isinstance(capabilities, list) and "vision" in capabilities
        and not info.get("remote_model") and not info.get("remote_host")
    )


def _finding(reply):
    message = reply.get("message")
    if reply.get("done") is not True or reply.get("done_reason") not in (None, "stop") or not isinstance(message, dict):
        raise ValueError("Ollama inference did not complete")
    if message.get("tool_calls"):
        raise ValueError("Tool output is outside the observation schema")
    payload = json.loads(message["content"])
    if not isinstance(payload, dict) or set(payload) != set(SCHEMA["required"]):
        raise ValueError("Invalid observation fields")
    finding = payload["finding"]
    quality = payload["quality"]
    observation = payload["observation"]
    if finding not in FINDINGS or quality not in QUALITIES or not isinstance(observation, str):
        raise ValueError("Invalid observation values")
    observation = " ".join(observation.split())
    if not 1 <= len(observation) <= 240:
        raise ValueError("Invalid observation length")
    if quality == "low" or finding == "unreadable":
        finding, quality = "unreadable", "low"
    elif quality != "ok":
        finding = "unknown"
    return {"finding": finding, "quality": quality, "observation": observation}


def _image_message(jpeg, reference):
    prompt = PROMPT
    images = [jpeg]
    if reference is not None:
        if (not isinstance(reference, bytes) or not 4 < len(reference) <= MAX_FRAME_BYTES
                or not reference.startswith(b"\xff\xd8") or not reference.endswith(b"\xff\xd9")):
            raise ValueError("Invalid reference")
        images.insert(0, reference)
        prompt = (
            "There are two ordered images. Image 1 is a past false alarm the operator labelled NORMAL. "
            "Use it only as an example of ordinary geometry. Judge ONLY image 2 (the current frame) "
            "independently using the following criteria. Similarity alone never proves normality. "
            "Check for new or different loose strands even when the background looks the same. "
            "Do not use image 1 to fill in obscured or uncertain regions of image 2. " + PROMPT)
    return {"role": "user", "content": prompt, "images": [base64.b64encode(image).decode("ascii") for image in images]}


def analyze_frame(jpeg, *, timeout=None, reference=None):
    """Return one model opinion for an in-memory JPEG and its SHA-256 evidence ID."""
    if timeout is None:
        # Boot Camp runs Ollama on the CPU. Image prompt evaluation alone can exceed 60 seconds.
        timeout = WINDOWS_TIMEOUT if platform == "win32" else DEFAULT_TIMEOUT
    start = time.monotonic()
    result = {"model": MODEL, "frame_id": None, "finding": "unknown", "quality": "unknown",
              "observation": "", "error": None}
    if (not isinstance(jpeg, bytes) or not 4 < len(jpeg) <= MAX_FRAME_BYTES
            or not jpeg.startswith(b"\xff\xd8") or not jpeg.endswith(b"\xff\xd9")):
        result["error"] = "유효한 JPEG가 필요합니다"
    else:
        result["frame_id"] = hashlib.sha256(jpeg).hexdigest()
        try:
            # Only this numeric loopback, no proxy, hostname lookup, redirect or cloud model.
            with closing(client.HTTPConnection("127.0.0.1", 11434, timeout=timeout)) as connection:
                if _is_local_vision_model(_post(connection, "/api/show", {"model": MODEL})):
                    reply = _post(connection, "/api/chat", {
                        "model": MODEL, "stream": False, "think": False, "keep_alive": "30s",
                        "options": {"temperature": 0, "num_predict": 192},
                        "format": SCHEMA,
                        "messages": [_image_message(jpeg, reference)],
                    })
                    result.update(_finding(reply))
                else:
                    result["error"] = "설치된 로컬 Vision 모델을 확인할 수 없습니다"
        except (TimeoutError, socket.timeout):
            result["error"] = "로컬 Vision 응답 시간 초과"
        except (OSError, client.HTTPException, RuntimeError):
            result["error"] = "로컬 Ollama 또는 Vision 모델에 접근할 수 없습니다"
        except (KeyError, TypeError, ValueError):
            result["error"] = "로컬 Vision 응답을 판독할 수 없습니다"
    result["elapsed_ms"] = round((time.monotonic() - start) * 1000)
    return result
