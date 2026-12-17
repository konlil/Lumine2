"""Replay a Lumine JSONL locally; no server, desktop capture or game input required."""

import argparse
import base64
from pathlib import Path
import sys
from time import perf_counter

import cv2
import numpy as np
import orjson

from lumine2_client.model.frame_transport import FrameEncoder

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "server"))
from sash.frame_transport import FrameDecoder, unpack


def benchmark(path, crf, keyint, limit):
    intra = FrameEncoder(crf, 1)
    video = FrameEncoder(crf, keyint)
    receiver = FrameDecoder()
    samples = []
    text_frames = 0
    with path.open("rb") as source:
        for line in source:
            row = orjson.loads(line)
            if not row.get("processed_frame") or row.get("inference_status") != "completed":
                continue
            if row.get("transport_timing", {}).get("frame_type", "jpeg") != "jpeg":
                raise ValueError("Use a baseline JPEG log, not an already compressed run")
            if not row.get("system_message"):
                raise ValueError("Use a reasoning log containing system_message")
            frame = cv2.imdecode(np.frombuffer(base64.b64decode(row["processed_frame"]), np.uint8), 1)
            content = [dict(type="image_url", image_url="data:image/jpeg;base64," + row["processed_frame"])]
            text = row.get("soc_observation", {}).get("text")
            if text is not None:
                content.append(dict(type="text", text=text))
            user = dict(role="user", observation_index=row["observation_index"], content=content)
            payload = dict(model="Lumine2", stream=False, max_tokens=512, include_reasoning_context=True,
                           messages=[row["system_message"], user])
            key, _ = intra.pack(payload, frame)
            start = perf_counter()
            data, kind = video.pack(payload, frame)
            encoded = perf_counter()
            body, packet = unpack(data)
            receiver.restore(body, packet)
            video.reference = receiver.reference
            decoded = perf_counter()
            assert body["messages"][0] == row["system_message"]
            assert body["messages"][1]["observation_index"] == row["observation_index"]
            image, *parts = body["messages"][1]["content"]
            assert parts == ([] if text is None else [dict(type="text", text=text)])
            text_frames += int(text is not None)
            url = image["image_url"]
            restored = cv2.imdecode(np.frombuffer(base64.b64decode(url.split(",", 1)[1]), np.uint8), 1)
            assert restored.shape == frame.shape
            samples.append((row["transport_timing"]["request_bytes"], len(key), len(data), kind == "key",
                            (encoded-start)*1000, (decoded-encoded)*1000, cv2.PSNR(frame, restored)))
            if limit and len(samples) >= limit:
                break
    if not samples:
        raise ValueError("No completed JPEG observations")
    jpeg, intra, wire, key, enc, dec, psnr = np.array(samples).T
    return dict(log=path.name, frames=len(samples), text_frames=text_frames,
                crf=crf, keyint=keyint, keys=int(key.sum()),
                jpeg_KiB=jpeg.mean()/1024, intra_KiB=intra.mean()/1024, video_KiB=wire.mean()/1024,
                video_p95_KiB=np.percentile(wire, 95)/1024, saved_pct=100*(1-wire.sum()/jpeg.sum()),
                inter_vs_intra_saved_pct=100*(1-wire.sum()/intra.sum()), encode_ms=enc.mean(),
                restore_ms=dec.mean(), psnr_db=psnr.mean(), psnr_p05_db=np.percentile(psnr, 5))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--crf", type=int, default=26)
    parser.add_argument("--keyint", type=int, default=30)
    parser.add_argument("--limit", type=int, default=0)
    result = benchmark(**vars(parser.parse_args()))
    print(orjson.dumps({k: round(float(v), 3) if isinstance(v, np.floating) else v
                        for k, v in result.items()}, option=orjson.OPT_INDENT_2).decode())
