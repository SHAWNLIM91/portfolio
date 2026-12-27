"""Private, per-printer examples. Never return an event or a control decision."""
import base64
import hashlib
import math
import struct

MAX_JPEG = 512 * 1024
MAX_BODY = 704 * 1024
LIMIT = 300


def decode(encoded):
    if not isinstance(encoded, str) or len(encoded) > MAX_BODY:
        raise ValueError("invalid image")
    data = base64.b64decode(encoded, validate=True)
    if not (16 < len(data) <= MAX_JPEG and data.startswith(b"\xff\xd8") and data.endswith(b"\xff\xd9")):
        raise ValueError("invalid JPEG")
    # Check dimensions before asking any decoder to allocate memory.
    pos = 2
    size = None
    while pos + 4 < len(data) and data[pos] == 255:
        marker = data[pos + 1]
        length = int.from_bytes(data[pos + 2:pos + 4], "big")
        if length < 2 or pos + 2 + length > len(data):
            raise ValueError("invalid segment")
        if marker in (192, 194):
            if size or length < 11:
                raise ValueError("invalid frame")
            size = struct.unpack_from(">HH", data, pos + 5)
        elif marker == 218:
            if size and min(size) >= 64 and max(size) <= 1280 and pos + length + 16 < len(data):
                return data
            break
        elif marker not in (196, 219, 221, 254) and not 224 <= marker <= 239:
            raise ValueError("unsupported marker")
        pos += 2 + length
    raise ValueError("invalid frame")


def features(jpeg):
    try:
        import cv2
        import numpy as np
    except (ImportError, OSError):
        return None
    try:
        image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
        if image is None:
            raise ValueError("unreadable photo")
        small = cv2.resize(image, (192, 108), interpolation=cv2.INTER_AREA)
        # Layout of edges in the print area, independent of filament colour.
        edges = cv2.Canny(small, 45, 115)[28:108]
        return cv2.resize(edges, (16, 8), interpolation=cv2.INTER_AREA).tobytes()
    except cv2.error as exc:
        raise ValueError("unreadable photo") from exc


def nearest(rows, jpeg):
    if not rows:
        return None
    try:
        query = features(jpeg)
    except ValueError:
        return None
    if query:
        indexed = [r for r in rows if r["feature"] and len(r["feature"]) == len(query)]
        if indexed:
            return min(indexed, key=lambda r: math.dist(query, r["feature"]))
    # Minimal installs without OpenCV sample the library across distinct frames.
    return rows[int(hashlib.sha256(jpeg).hexdigest()[:8], 16) % len(rows)]
