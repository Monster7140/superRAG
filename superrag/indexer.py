"""Adds files in the background: read, cut into passages, make vectors, save."""
from __future__ import annotations

import hashlib
import logging
import re
import shutil
import threading
import time
import uuid
from collections import Counter
from pathlib import Path

from . import config, paths, retrieval
from .chunking import chunk
from .llama import ModelError
from .parsers import EXTENSIONS, ParseError, parse
from .text import language

log = logging.getLogger("superrag")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while b := f.read(1 << 20):
            h.update(b)
    return h.hexdigest()


class Indexer:
    def __init__(self, store, models, plan_fn):
        self.store, self.models, self.plan_fn = store, models, plan_fn
        self.wake = threading.Event()
        self.hold = False       # fine-tuning needs the GPU
        self.blocked = ""       # why indexing cannot go on
        self.reembed = (0, 0)
        self._stop = False
        self.thread = threading.Thread(target=self._loop, daemon=True, name="indexer")

    def start(self):
        self.thread.start()
        self.wake.set()

    def stop(self):
        self._stop = True
        self.wake.set()

    # -- adding -----------------------------------------------------------
    def add(self, src: Path, name: str, collection: int, move=False) -> dict:
        """Copy a file into the data folder and queue it."""
        name = re.sub(r"[\x00-\x1f]", "", Path(name.replace("\\", "/")).name).strip() or "file"
        ext = Path(name).suffix.lower()
        if ext not in EXTENSIONS:
            return {"name": name, "ok": False, "error": f"{ext or 'This type of file'} is not supported"}
        sha = sha256(src)
        same = self.store.one("SELECT id,name FROM documents WHERE sha=? AND collection_id=?", (sha, collection))
        if same:
            return {"name": name, "ok": False, "duplicate": True, "error": f"Already added as {same['name']}"}
        stored = f"{uuid.uuid4().hex}{ext}"
        dst = paths.FILES / stored
        (shutil.move if move else shutil.copyfile)(str(src), str(dst))
        old = self.store.one("SELECT id FROM documents WHERE name=? AND collection_id=?", (name, collection))
        if old:  # a newer version of the same file replaces the old one
            self.remove(old["id"])
        i = self.store.run("INSERT INTO documents(collection_id,name,stored,sha,size,added) VALUES(?,?,?,?,?,?)",
                           (collection, name, stored, sha, dst.stat().st_size, time.time()))
        self.wake.set()
        return {"name": name, "ok": True, "id": i, "replaced": bool(old)}

    def remove(self, doc_id: int):
        stored = self.store.delete_doc(doc_id)
        if stored:
            (paths.FILES / stored).unlink(missing_ok=True)

    def requeue(self, doc_id: int):
        self.store.set_doc(doc_id, status="queued", progress=0, error="", warnings="")
        self.wake.set()

    # -- background work ---------------------------------------------------
    def _loop(self):
        while not self._stop:
            self.wake.wait(5)
            self.wake.clear()
            while not self._stop and not self.hold:
                d = self.store.one("SELECT * FROM documents WHERE status='queued' ORDER BY id LIMIT 1")
                try:
                    if d:
                        self._index(d)
                    elif not self._refresh_vectors():
                        break
                    self.blocked = ""
                except ModelError as e:  # nothing is wrong with the file: wait and try again
                    self.blocked = str(e)
                    if d:
                        self.store.set_doc(d["id"], status="queued", progress=0)
                    break
                except Exception:
                    log.exception("indexer")
                    self.blocked = "Indexing stopped because of an unexpected problem. See data/logs/app.log."
                    break

    def _index(self, d: dict):
        i, path = d["id"], paths.FILES / d["stored"]
        try:
            self.store.set_doc(i, status="reading", progress=0, error="")
            self.store.clear_doc(i)
            last = [0.0]

            def prog(done, total):
                if time.time() - last[0] > 0.5:
                    last[0] = time.time()
                    self.store.set_doc(i, progress=0.5 * done / max(total, 1))

            parsed = parse(path, prog)
            chunks = chunk(parsed.blocks, Path(d["name"]).stem, config.get("index.chunk_tokens"), config.get("index.overlap_tokens"))
            if not chunks:
                raise ParseError("No text was found in this file")
            self.store.set_doc(i, status="indexing", progress=0.5, pages=parsed.pages)
            vecs, step = [], max(32, config.get("index.embed_batch") * 4)
            sig = retrieval.signature(self.plan_fn())
            for k in range(0, len(chunks), step):
                if not self.store.one("SELECT 1 FROM documents WHERE id=?", (i,)):
                    return  # deleted meanwhile
                vecs.append(self.models.embed([c.context + "\n" + c.text for c in chunks[k:k + step]]))
                self.store.set_doc(i, progress=0.5 + 0.48 * min(1, (k + step) / len(chunks)))
            import numpy as np
            langs = [language(c.text) for c in chunks]
            self.store.add_chunks(i, chunks, np.vstack(vecs), sig, langs)
            self.store.add_tables(i, parsed.tables)
            main = [k for k, n in Counter(langs).most_common() if n >= 0.15 * len(langs)]
            self.store.set_doc(i, status="ready", progress=1, chunks=len(chunks), lang=",".join(main),
                               warnings="\n".join(parsed.warnings))
            self.store.touch()
        except ParseError as e:
            self.store.set_doc(i, status="error", error=str(e))
        except ModelError:
            raise
        except Exception as e:
            if not self.store.one("SELECT 1 FROM documents WHERE id=?", (i,)):
                return
            log.exception("could not index document %s", i)
            self.store.clear_doc(i)
            self.store.set_doc(i, status="error", error=f"This file could not be read ({type(e).__name__}). Details are in data/logs/app.log.")

    def _refresh_vectors(self) -> bool:
        """After the search model changes, make new vectors from the saved text."""
        sig = retrieval.signature(self.plan_fn())
        if sig == "none":
            return False
        total = self.store.one("SELECT COUNT(*) n FROM chunks")["n"]
        rows = self.store.all("SELECT id,text,context FROM chunks WHERE sig<>? ORDER BY id LIMIT 128", (sig,))
        if not rows:
            self.reembed = (0, 0)
            return False
        left = self.store.one("SELECT COUNT(*) n FROM chunks WHERE sig<>?", (sig,))["n"]
        self.reembed = (total - left, total)
        self.store.set_vectors([r["id"] for r in rows], self.models.embed([r["context"] + "\n" + r["text"] for r in rows]), sig)
        return True
