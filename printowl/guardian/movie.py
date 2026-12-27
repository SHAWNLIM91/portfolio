"""Small, seekable MJPEG AVI segments from existing P1S JPEGs. No codec process."""
from struct import pack


def chunk(tag, payload):
    return tag + pack("<I", len(payload)) + payload + (b"\0" if len(payload) % 2 else b"")


def header(w, h, count, length, maximum):
    # P1S nominal cadence is one frame per two seconds. CSV holds actual times.
    main = pack("<14I", 2000000, maximum, 0, 16, count, 0, 1, maximum, w, h, 0, 0, 0, 0)
    stream = pack("<4s4sIHH8I4h", b"vids", b"MJPG", 0, 0, 0, 0, 2, 1, 0, count,
                  maximum, 0xffffffff, 0, 0, 0, w, h)
    bitmap = pack("<IiiHH4sIiiII", 40, w, h, 1, 24, b"MJPG", w*h*3, 0, 0, 0, 0)
    video = chunk(b"LIST", b"strl" + chunk(b"strh", stream) + chunk(b"strf", bitmap))
    hdrl = chunk(b"LIST", b"hdrl" + chunk(b"avih", main) + video)
    size = 4 + len(hdrl) + 12 + length + 8 + 16*count
    return b"RIFF" + pack("<I", size) + b"AVI " + hdrl + b"LIST" + pack("<I", 4 + length) + b"movi"


class Movie:
    def __init__(self, path, dimensions):
        self.dimensions = dimensions
        self.index = bytearray()
        self.size = self.maximum = 0
        self.path = path
        self.file = path.open("xb")

    def append(self, jpeg):
        # Refresh the index after every frame so stopping the Windows task between
        # two frames leaves a playable video even without a shutdown callback.
        record = chunk(b"00dc", jpeg)
        self.index.extend(pack("<4sIII", b"00dc", 16, self.size+4, len(jpeg)))
        self.maximum = max(self.maximum, len(jpeg))
        count = len(self.index)//16
        prefix = header(*self.dimensions, count, self.size+len(record), self.maximum)
        self.file.seek(len(prefix) + self.size)
        self.file.write(record)
        self.file.write(chunk(b"idx1", bytes(self.index)))
        self.file.seek(0)
        self.file.write(prefix)
        self.file.flush()
        import os
        self.length = os.fstat(self.file.fileno()).st_size
        if self.length != len(prefix) + self.size + len(record) + 8 + len(self.index):
            raise OSError("AVI length mismatch")
        self.size += len(record)
        return count

    def close(self):
        self.file.close()
