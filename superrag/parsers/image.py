from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, ImageSequence, UnidentifiedImageError

from ..text import clean
from . import Block, Parsed, ParseError, layout, ocr


def parse(path: Path, progress) -> Parsed:
    if not ocr.available():
        raise ParseError("Pictures need the OCR models in models/ocr")
    out = Parsed()
    try:
        im = Image.open(path)
        frames = getattr(im, "n_frames", 1)
        for i, fr in enumerate(ImageSequence.Iterator(im)):
            progress(i, frames)
            fr = ImageOps.exif_transpose(fr.convert("RGB"))
            if max(fr.size) < 1000:  # small screenshots read better enlarged
                fr = fr.resize((fr.width * 2, fr.height * 2), Image.LANCZOS)
            segs, _ = ocr.read(np.asarray(fr))
            for g in layout.order(segs, fr.width):
                t = clean(layout.to_text(g))
                if t:
                    out.blocks.append(Block(t, "text", f"page {i + 1}" if frames > 1 else "picture", i + 1, ocr=True))
            out.pages = i + 1
    except (UnidentifiedImageError, OSError) as e:
        raise ParseError(f"The picture cannot be opened ({type(e).__name__})")
    if not out.blocks:
        out.warnings.append("No text was found in this picture")
    return out
