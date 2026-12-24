"""Text recognition for scans and pictures. Runs on the CPU, fully offline."""
from __future__ import annotations

import threading

import numpy as np

from .. import paths
from .layout import Seg

_lock = threading.Lock()
_engines: dict[str, object] = {}
_missing = False


def _engine(rec: str):
    from rapidocr import RapidOCR
    folder = paths.MODELS / "ocr"
    if rec not in _engines:
        params = {
            "Global.log_level": "error",
            "Global.use_cls": False,
            "Global.text_score": 0.45,
            "Global.max_side_len": 4000,
            "Det.model_path": str(folder / "det.onnx"),
            "Det.limit_side_len": 1280,
            "Det.limit_type": "max",
            "Rec.model_path": str(folder / f"{rec}.onnx"),
            "Rec.rec_keys_path": str(folder / f"{rec}.txt"),
        }
        _engines[rec] = RapidOCR(params=params)
    return _engines[rec]


def available() -> bool:
    folder = paths.MODELS / "ocr"
    return all((folder / f).exists() for f in ("det.onnx", "rec_ko_en.onnx", "rec_ko_en.txt"))


def _run(img, rec):
    r = _engine(rec)(img, use_det=True, use_cls=False, use_rec=True)
    if r is None or r.boxes is None or not r.txts:
        return [], 0.0
    segs = []
    for box, txt, score in zip(r.boxes, r.txts, r.scores):
        if txt.strip():
            b = np.asarray(box, dtype=float)
            segs.append(Seg(b[:, 0].min(), b[:, 1].min(), b[:, 0].max(), b[:, 1].max(), txt.strip()))
    n = sum(len(t) for t in r.txts) or 1
    return segs, float(sum(s * len(t) for s, t in zip(r.scores, r.txts)) / n)


def read(img: np.ndarray) -> tuple[list[Seg], float]:
    """RGB image to text segments, with the average confidence."""
    if not available():
        return [], 0.0
    with _lock:
        bgr = img[:, :, ::-1] if img.ndim == 3 else np.stack([img] * 3, -1)
        bgr = np.ascontiguousarray(bgr)
        segs, conf = _run(bgr, "rec_ko_en")
        other = paths.MODELS / "ocr" / "rec_multi.onnx"
        if conf < 0.80 and other.exists():  # maybe another script: try the wide model
            s2, c2 = _run(bgr, "rec_multi")
            if c2 > conf + 0.05:
                return s2, c2
        return segs, conf
