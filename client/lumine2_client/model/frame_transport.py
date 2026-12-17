"""Optional, one-access-unit-per-request screen transport. The client has one inference worker."""

from fractions import Fraction
import logging
import os
import zlib

import cv2
import orjson


MEDIA_TYPE = "application/vnd.lumine.h264-v1"
MAX_TEXT_BYTES = 16 * 1024


def negotiate(health, *, require_user_text=False):
    mode = os.getenv("LUMINE_FRAME_TRANSPORT", "auto").strip().lower()
    if mode not in ("auto", "jpeg", "h264"):
        raise ValueError("LUMINE_FRAME_TRANSPORT must be auto, jpeg or h264")
    if mode == "jpeg":
        return None
    if "h264-v1" not in (health.get("frame_transports") or []):
        if mode == "h264" or require_user_text:
            logging.warning("Server does not advertise h264-v1; using JPEG.")
        return None
    if require_user_text and health.get("h264_user_text") is not True:
        logging.warning("Server lacks h264_user_text. Using JPEG to preserve game state.")
        return None
    try:
        import av
        av.Codec("libx264", "w")
    except (ImportError, OSError, ValueError):
        logging.warning("PyAV with libx264 unavailable; using JPEG.")
        return None
    return FrameEncoder(int(os.getenv("LUMINE_H264_CRF", "26")),
                        int(os.getenv("LUMINE_H264_KEYINT", "30")))


class FrameEncoder:
    def __init__(self, crf=26, keyint=30):
        if not 1 <= crf <= 51 or not 1 <= keyint <= 300:
            raise ValueError("LUMINE_H264_CRF must be 1..51 and LUMINE_H264_KEYINT 1..300")
        self.crf, self.keyint = crf, keyint
        self.reset()

    def reset(self):
        self.reference = self._codec = self._system = self._shape = None
        self._pts = 0

    def _open(self, width, height):
        import av
        codec = av.CodecContext.create("libx264", "w")
        codec.width, codec.height = width, height
        codec.pix_fmt = "yuv420p"
        codec.time_base = Fraction(1, 5)
        codec.framerate = Fraction(5, 1)
        codec.thread_count = 4
        codec.options = {
            "preset": "veryfast", "tune": "zerolatency", "crf": str(self.crf),
            "x264-params": f"keyint={self.keyint}:min-keyint=1:bframes=0:repeat-headers=1:annexb=1",
        }
        return codec

    def pack(self, payload, bgr):
        """Consume the ACK now. A failed HTTP exchange forces a fresh IDR on the next call."""
        import av
        system, user = payload["messages"]
        # Keep the original image and text intact for a possible JPEG resync.
        # A caller with separate pixels may already have omitted the image.
        parts = user["content"]
        if not isinstance(parts, list):
            raise ValueError("Expected a list of frame parts")
        if parts and isinstance(parts[0], dict) and parts[0].get("type") == "image_url":
            parts = parts[1:]
        if parts:
            part = parts[0]
            if (len(parts) != 1 or not isinstance(part, dict) or set(part) != {"type", "text"}
                    or part["type"] != "text" or not isinstance(part["text"], str)
                    or len(part["text"].encode("utf-8")) > MAX_TEXT_BYTES):
                raise ValueError("Expected one optional text block within the H.264 limit")
        h, w = bgr.shape[:2]
        if not self.reference or self._shape != (h, w) or system != self._system:
            self.reset()
            self._codec = self._open(w + w % 2, h + h % 2)
            self._system, self._shape = system.copy(), (h, w)
        base, self.reference = self.reference, None
        if h % 2 or w % 2:
            bgr = cv2.copyMakeBorder(bgr, 0, h % 2, 0, w % 2, cv2.BORDER_REPLICATE)
        frame = av.VideoFrame.from_ndarray(bgr, format="bgr24")
        frame.pts = self._pts
        self._pts += 1
        packet, = self._codec.encode(frame)
        if packet.is_keyframe:
            base = None
        elif not base:
            raise ValueError("Encoder did not produce a keyframe after reset")
        # Text belongs to this frame and never affects the reference chain.
        messages = [dict(user, content=parts)]
        if base is None:
            messages.insert(0, system)
        data = bytes(packet)
        meta = dict(base=base, width=w, height=h, crc32=zlib.crc32(data))
        header = orjson.dumps(dict(payload, messages=messages, frame_meta=meta))
        return header + b"\n" + data, "key" if base is None else "delta"
