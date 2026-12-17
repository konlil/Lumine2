"""Decode one optional H.264 upload into an independent, history-compatible image."""

import base64
import io
import json
import uuid
import zlib

try:
    import av
    av.Codec("h264", "r")
except (ImportError, OSError, ValueError):
    av = None


MEDIA_TYPE = "application/vnd.lumine.h264-v1"
TRANSPORTS = ["jpeg", "h264-v1"] if av is not None else ["jpeg"]
MAX_TEXT_BYTES = 16 * 1024


class FrameRejected(ValueError):
    """No model turn was submitted. The client can send this frame again as JPEG."""


def unpack(raw):
    split = raw.find(b"\n", 0, 256 * 1024)
    if split <= 0 or not 0 < len(raw) - split - 1 <= 8 * 1024 * 1024:
        raise FrameRejected("Invalid frame envelope length")
    try:
        body = json.loads(raw[:split])
        meta = body["frame_meta"]
        base, w, h = meta["base"], meta["width"], meta["height"]
        messages = body["messages"]
        if not (type(w) is int and type(h) is int and 1 <= w <= 1920 and 1 <= h <= 1080):
            raise FrameRejected("Invalid frame dimensions")
        if not isinstance(messages, list) or len(messages) != (2 if base is None else 1):
            raise FrameRejected("Invalid messages for video frame")
        if base is None:
            if messages[0]["role"] != "system" or not isinstance(messages[0]["content"], str):
                raise FrameRejected("Keyframe requires a prompt")
        elif not isinstance(base, str) or len(base) != 32:
            raise FrameRejected("Invalid reference")
        content = messages[-1]["content"]
        if messages[-1]["role"] != "user" or body.get("stream"):
            raise FrameRejected("Expected one non-streaming observation")
        # The image lives exclusively in the binary suffix. Validate the optional
        # text before acquiring a slot or advancing the decoder reference.
        if not isinstance(content, list) or len(content) > 1:
            raise FrameRejected("Expected at most one text block")
        if content:
            part = content[0]
            if (not isinstance(part, dict) or set(part) != {"type", "text"}
                    or part["type"] != "text" or not isinstance(part["text"], str)
                    or len(part["text"].encode("utf-8")) > MAX_TEXT_BYTES):
                raise FrameRejected("Invalid frame text")
        packet = raw[split + 1:]
        if zlib.crc32(packet) != meta["crc32"]:
            raise FrameRejected("Damaged frame")
        return body, packet
    except (KeyError, TypeError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise FrameRejected("Invalid frame metadata") from exc


class FrameDecoder:
    """One decoder per SASH request slot. Never store video deltas in model history."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.reference = self._codec = self._system = self._size = None

    def restore(self, body, packet):
        meta = body.pop("frame_meta")
        w, h, base = meta["width"], meta["height"], meta["base"]
        if av is None:
            raise FrameRejected("H.264 decoder unavailable")
        if base is not None and (self.reference != base or self._size != (w, h)):
            raise FrameRejected("Missing frame reference")
        # Once decoding starts, never acknowledge an earlier decoder state, even on failure.
        self.reference = None
        try:
            if base is None:
                self._codec = av.CodecContext.create("h264", "r")
                self._codec.thread_count = 1
                self._codec.options = {"err_detect": "explode", "max_pixels": str(1920 * 1088)}
                self._system = body["messages"][0].copy()
                self._size = (w, h)
            else:
                body["messages"].insert(0, self._system.copy())
            frame, = self._codec.decode(av.Packet(packet))
            if (frame.is_corrupt or (base is None and not frame.key_frame) or
                    (frame.width, frame.height) != (w + w % 2, h + h % 2)):
                raise FrameRejected("Unexpected decoded frame")
            image = frame.to_image()
            if image.size != (w, h):
                image = image.crop((0, 0, w, h))
            buf = io.BytesIO()
            image.save(buf, format="JPEG", quality=95)
            url = "data:image/jpeg;base64," + base64.b64encode(buf.getbuffer()).decode("ascii")
            # Each turn carries its own text, including deltas. Only the system
            # message is shared with the previous turn.
            body["messages"][-1]["content"].insert(0, {"type": "image_url", "image_url": url})
        except (ValueError, OSError, av.error.FFmpegError) as exc:
            self.reset()
            raise FrameRejected("Cannot reconstruct frame") from exc
        self.reference = uuid.uuid4().hex
