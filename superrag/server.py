"""The local web server behind both the web page and the desktop app."""
from __future__ import annotations

import json
import logging
import logging.handlers
import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from . import __version__, config, hardware, models, paths
from .engine import Engine, source_files
from .finetune import data as ftdata
from .finetune import jobs as ftjobs
from .llama import ModelError
from .parsers import EXTENSIONS

log = logging.getLogger("superrag")
app = FastAPI(title="SuperRAG", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
E: Engine = None  # set by create()
J: ftjobs.Jobs = None
_started = time.time()
_hw_cache = (0.0, {})


def create() -> FastAPI:
    global E, J
    paths.ensure()
    if not log.handlers:
        h = logging.handlers.RotatingFileHandler(paths.LOGS / "app.log", maxBytes=2_000_000, backupCount=2, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    E = Engine()
    J = ftjobs.Jobs(E)
    E.indexer.start()
    return app


@app.on_event("shutdown")
def _shutdown():
    if J:
        J.stop()
    if E:
        E.close()


# -- safety: other web sites open in the same browser must not reach this server -------------
@app.middleware("http")
async def guard(request: Request, call_next):
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    local = config.get("server.host") in ("127.0.0.1", "localhost", "::1")
    if local and host not in ("127.0.0.1", "localhost", "::1", "testserver"):
        return JSONResponse({"detail": "Open this page at http://127.0.0.1"}, 403)
    origin = request.headers.get("origin")
    if origin and request.method not in ("GET", "HEAD") and origin.split("//", 1)[-1] != request.headers.get("host"):
        return JSONResponse({"detail": "Requests from other sites are not allowed"}, 403)
    r = await call_next(request)
    r.headers["Content-Security-Policy"] = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
                                            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'")
    r.headers["X-Content-Type-Options"] = "nosniff"
    if not request.url.path.startswith("/static/fonts"):
        r.headers["Cache-Control"] = "no-cache"
    return r


@app.exception_handler(ModelError)
async def _model_error(_, e):
    return JSONResponse({"detail": str(e)}, 503)


@app.exception_handler(ValueError)
async def _value_error(_, e):
    return JSONResponse({"detail": str(e)}, 400)


def _is_local(request: Request):
    if request.client and request.client.host not in ("127.0.0.1", "::1", "testclient"):
        raise HTTPException(403, "This is only possible on the computer that runs SuperRAG")


def _hw() -> dict:
    global _hw_cache
    if time.time() - _hw_cache[0] > 2:
        _hw_cache = (time.time(), hardware.detect())
    return _hw_cache[1]


# -- status and settings ----------------------------------------------------------------------
@app.get("/api/status")
def status():
    s = E.store
    counts = s.one("SELECT COUNT(*) docs, COALESCE(SUM(status='ready'),0) ready, COALESCE(SUM(status='error'),0) failed, "
                   "COALESCE(SUM(status IN ('queued','reading','indexing')),0) waiting, COALESCE(SUM(chunks),0) chunks FROM documents")
    p = E.plan
    job = J.current
    return {
        "version": __version__, "hardware": _hw(), "counts": counts,
        "models": {r: {"file": p.get(r), "state": E.models.servers[r].state, "error": E.models.servers[r].error} for r in E.models.servers},
        "adapter": config.get("models.adapter"), "backend": p["backend"], "notes": p["notes"], "estimate_mb": p["estimate_mb"],
        "indexing": {"blocked": E.indexer.blocked, "reembed": E.indexer.reembed}, "paused": E.models.paused,
        "job": {k: job[k] for k in ("id", "kind", "stage", "progress")} if job else None,
        "ready": bool(p["llm"] and p["embedding"]),
    }


@app.get("/api/settings")
def settings():
    return {"settings": config.describe(), "file": str(paths.SETTINGS)}


@app.post("/api/settings")
def save_settings(changes: dict = Body(...)):
    if J.current and J.current["kind"] != "generate":
        raise ValueError("Settings cannot change while fine-tuning runs")
    for k, v in changes.items():  # check that chosen models exist
        kind = config.SCHEMA.get(k, ("", ""))[1]
        if kind.startswith("model:") and v not in (None, "auto", "none"):
            if v not in [m["file"] for m in models.installed(kind[6:])]:
                raise ValueError(f"{v} is not in the models folder")
    config.update(changes)
    E.replan()
    E.store.touch()
    E.indexer.wake.set()
    return settings()


@app.get("/api/hardware")
def hw_page():
    hw = hardware.detect()
    plan = E.replan()
    return {"hardware": hw, "plan": plan, "upgrades": models.upgrades(hw, plan), "tiers": models.catalog()["tiers"]}


@app.get("/api/models")
def list_models():
    E.replan()
    return {"folder": str(paths.MODELS), "active": {k: E.plan.get(k) for k in ("llm", "embedding", "reranker")},
            "adapter": config.get("models.adapter"), **{k: models.installed(k) for k in paths.MODEL_KINDS}}


@app.post("/api/models/load")
def load_models():
    """Start all models now, so that the first question is fast."""
    for r in ("embedding", "reranker", "llm"):
        if E.plan.get(r) or r != "reranker":
            E.models.ensure(r)
    return {"ok": True}


@app.post("/api/models/unload")
def unload_models():
    E.models.stop()
    return {"ok": True}


@app.post("/api/models/test")
def test_speed():
    """Measure this computer: tokens per second of the answer model."""
    srv = E.models.ensure("llm")
    r = srv.post("/completion", {"prompt": "Write a detailed description of how a warehouse receives goods.\n", "n_predict": 96,
                                 "temperature": 0, "ignore_eos": True, "cache_prompt": False})
    t = r["timings"]
    p = srv.post("/completion", {"prompt": "The warehouse receives goods every day and stores them. " * 100, "n_predict": 1, "cache_prompt": False})["timings"]
    return {"write": round(t["predicted_per_second"], 1), "read": round(p["prompt_per_second"], 1), "gpus": hardware.gpus()}


@app.post("/api/open-folder")
def open_folder(request: Request, kind: str = Body(..., embed=True)):
    _is_local(request)
    folder = {"data": paths.DATA, "models": paths.MODELS, "logs": paths.LOGS}.get(kind) or (paths.MODELS / kind if kind in paths.MODEL_KINDS else None)
    if not folder:
        raise ValueError("Unknown folder")
    try:
        os.startfile(folder) if os.name == "nt" else subprocess.Popen(["xdg-open", str(folder)])
    except OSError:
        pass
    return {"path": str(folder)}


# -- collections and documents ------------------------------------------------------------------
@app.get("/api/collections")
def collections():
    return E.store.all("SELECT c.id,c.name,COUNT(d.id) docs,COALESCE(SUM(d.chunks),0) chunks,COALESCE(SUM(d.size),0) size "
                       "FROM collections c LEFT JOIN documents d ON d.collection_id=c.id GROUP BY c.id ORDER BY c.name COLLATE NOCASE")


def _name(n) -> str:
    n = str(n or "").strip()[:80]
    if not n:
        raise ValueError("Enter a name")
    return n


@app.post("/api/collections")
def new_collection(name: str = Body(..., embed=True)):
    n = _name(name)
    if E.store.one("SELECT 1 FROM collections WHERE name=? COLLATE NOCASE", (n,)):
        raise ValueError("A dataset with this name exists already")
    return {"id": E.store.run("INSERT INTO collections(name,created) VALUES(?,?)", (n, time.time())), "name": n}


@app.patch("/api/collections/{cid}")
def rename_collection(cid: int, name: str = Body(..., embed=True)):
    n = _name(name)
    if E.store.one("SELECT 1 FROM collections WHERE name=? COLLATE NOCASE AND id<>?", (n, cid)):
        raise ValueError("A dataset with this name exists already")
    E.store.run("UPDATE collections SET name=? WHERE id=?", (n, cid))
    return {"ok": True}


@app.delete("/api/collections/{cid}")
def delete_collection(cid: int):
    if E.store.one("SELECT COUNT(*) n FROM collections")["n"] <= 1:
        raise ValueError("The last dataset cannot be deleted")
    for d in E.store.all("SELECT id FROM documents WHERE collection_id=?", (cid,)):
        E.indexer.remove(d["id"])
    E.store.run("DELETE FROM collections WHERE id=?", (cid,))
    return {"ok": True}


@app.get("/api/documents")
def documents(collection: int | None = None):
    sql = "SELECT id,collection_id,name,size,status,progress,error,warnings,pages,chunks,lang,enabled,added FROM documents"
    return E.store.all(sql + (" WHERE collection_id=?" if collection else "") + " ORDER BY id DESC", (collection,) if collection else ())


def _collection(cid) -> int:
    c = E.store.one("SELECT id FROM collections WHERE id=?", (cid,)) if cid else E.store.one("SELECT id FROM collections ORDER BY id LIMIT 1")
    if not c:
        raise ValueError("This dataset does not exist")
    return c["id"]


@app.post("/api/documents")
async def upload(files: list[UploadFile] = File(...), collection: int = Form(0)):
    cid = _collection(collection)
    out = []
    for f in files:
        fd, tmp = tempfile.mkstemp(dir=paths.DATA, suffix=".part")
        try:
            with os.fdopen(fd, "wb") as t:
                while b := await f.read(1 << 20):
                    t.write(b)
            out.append(await run_in_threadpool(E.indexer.add, Path(tmp), f.filename or "file", cid, True))
        finally:
            Path(tmp).unlink(missing_ok=True)
    return {"results": out}


@app.post("/api/documents/path")
def add_path(request: Request, path: str = Body(...), collection: int = Body(0)):
    """Add a file, or every supported file in a folder, from this computer."""
    _is_local(request)
    cid = _collection(collection)
    p = Path(path.strip().strip('"'))
    if not p.exists():
        raise ValueError("This path does not exist")
    files = [p] if p.is_file() else sorted(f for f in p.rglob("*") if f.is_file() and f.suffix.lower() in EXTENSIONS and not f.name.startswith(("~$", ".")))
    if not files:
        raise ValueError("There are no supported files in this folder")
    out = []
    for f in files[:20000]:
        try:
            out.append(E.indexer.add(f, f.name if p.is_file() or f.parent == p else "_".join(f.relative_to(p).parts), cid))
        except OSError as e:
            out.append({"name": f.name, "ok": False, "error": e.strerror or "The file cannot be read"})
    return {"results": out}


def _doc(i) -> dict:
    d = E.store.one("SELECT * FROM documents WHERE id=?", (i,))
    if not d:
        raise HTTPException(404, "This document does not exist any more")
    return d


@app.patch("/api/documents/{i}")
def change_doc(i: int, change: dict = Body(...)):
    _doc(i)
    if "enabled" in change:
        E.store.set_doc(i, enabled=int(bool(change["enabled"])))
    if "collection" in change:
        E.store.set_doc(i, collection_id=_collection(int(change["collection"])))
    return {"ok": True}


@app.post("/api/documents/delete")
def delete_docs(ids: list[int] = Body(..., embed=True)):
    for i in ids:
        E.indexer.remove(i)
    return {"ok": True}


@app.post("/api/documents/reindex")
def reindex(ids: list[int] = Body([], embed=True)):
    for i in ids or [d["id"] for d in E.store.all("SELECT id FROM documents")]:
        E.indexer.requeue(i)
    return {"ok": True}


_INLINE = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp",
           ".txt": "text/plain; charset=utf-8"}


@app.get("/api/documents/{i}/file")
def original(i: int):
    d = _doc(i)
    f = paths.FILES / d["stored"]
    if not f.exists():
        raise HTTPException(404, "The stored file is missing")
    mt = _INLINE.get(f.suffix.lower())  # anything that could run scripts is only downloaded
    return FileResponse(f, filename=d["name"], media_type=mt or "application/octet-stream", content_disposition_type="inline" if mt else "attachment")


@app.get("/api/documents/{i}/chunks")
def doc_chunks(i: int, offset: int = 0, limit: int = 50):
    _doc(i)
    return {"total": E.store.one("SELECT COUNT(*) n FROM chunks WHERE doc_id=?", (i,))["n"],
            "items": E.store.all("SELECT id,seq,text,context,place,kind,page,ocr FROM chunks WHERE doc_id=? ORDER BY seq LIMIT ? OFFSET ?",
                                 (i, min(limit, 200), offset))}


@app.post("/api/search")
def search(question: str = Body(...), collections: list[int] | None = Body(None)):
    """Search without writing an answer. Useful to check what the app finds."""
    _, hits, _ = E.find(question, collections)
    return [{k: h[k] for k in ("doc", "doc_id", "place", "text", "score", "kind")} for h in hits[:20]]


# -- chat -------------------------------------------------------------------------------------------
@app.get("/api/chats")
def chats():
    return E.store.all("SELECT * FROM chats ORDER BY updated DESC LIMIT 500")


def _messages(cid: int) -> list[dict]:
    rows = E.store.all("SELECT * FROM messages WHERE chat_id=? ORDER BY id", (cid,))
    out = [dict({k: r[k] for k in ("id", "role", "text", "feedback", "created")}, **json.loads(r["extra"])) for r in rows]
    for m in out:
        m["files"] = source_files(m["text"], m.get("sources", []))
    return out


@app.get("/api/chats/{cid}")
def chat(cid: int):
    return _messages(cid)


@app.patch("/api/chats/{cid}")
def rename_chat(cid: int, title: str = Body(..., embed=True)):
    E.store.run("UPDATE chats SET title=? WHERE id=?", (_name(title), cid))
    return {"ok": True}


@app.delete("/api/chats/{cid}")
def delete_chat(cid: int):
    E.store.run("DELETE FROM chats WHERE id=?", (cid,))
    return {"ok": True}


_asks: dict[str, threading.Event] = {}


class _Answer(StreamingResponse):
    """Ends the work when the reader goes away. Otherwise a closed tab would block every later question."""

    def __init__(self, events, stop):
        super().__init__(events, media_type="application/x-ndjson", headers={"X-Accel-Buffering": "no"})
        self.events, self.stop = events, stop

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self.stop.set()
            threading.Thread(target=self._close, daemon=True).start()

    def _close(self):
        while True:
            try:
                return self.events.close()
            except ValueError:  # still running: it stops at the next word
                time.sleep(0.1)


@app.post("/api/ask")
def ask(question: str = Body(...), chat: int | None = Body(None), collections: list[int] | None = Body(None), token: str = Body("")):
    """Answer as a stream of JSON lines."""
    question = question.strip()[:8000]
    if not question:
        raise ValueError("Write a question first")
    st, now = E.store, time.time()
    if not chat or not st.one("SELECT 1 FROM chats WHERE id=?", (chat,)):
        chat = st.run("INSERT INTO chats(title,created,updated) VALUES(?,?,?)", (question[:60], now, now))
    history = [{"role": m["role"], "text": m["text"]} for m in _messages(chat) if not m.get("failed")][-6:]
    st.run("INSERT INTO messages(chat_id,role,text,created) VALUES(?,?,?,?)", (chat, "user", question, now))
    stop = threading.Event()
    if token:
        _asks[token] = stop

    def events():
        text, done = "", None
        line = lambda ev: json.dumps(ev, ensure_ascii=False) + "\n"
        t0 = time.time()
        srcs = []
        try:
            yield line({"type": "chat", "id": chat})
            if E.busy.locked():
                yield line({"type": "status", "text": "Waiting for the previous answer"})
            while not E.busy.acquire(timeout=0.5):
                if stop.is_set():
                    return
            try:
                for ev in E.ask(question, collections, history, stop):
                    if ev["type"] == "text":
                        text = ev["text"] if ev.get("replace") else text + ev["text"]
                    elif ev["type"] == "sources":
                        srcs = ev["sources"]
                    elif ev["type"] == "done":
                        done = ev
                        continue
                    yield line(ev)
            finally:
                E.busy.release()
            if done is None:  # stopped by the user
                done = {"type": "done", "text": text.strip() or "Stopped.", "sources": srcs if text.strip() else [], "found": bool(text), "warnings": [], "stopped": True}
            done["seconds"] = round(time.time() - t0, 1)
            extra = {k: done[k] for k in ("sources", "found", "warnings", "seconds", "used", "stopped") if k in done}
            done["id"] = st.run("INSERT INTO messages(chat_id,role,text,extra,created) VALUES(?,?,?,?,?)",
                                (chat, "assistant", done["text"], json.dumps(extra, ensure_ascii=False), time.time()))
            st.run("UPDATE chats SET updated=? WHERE id=?", (time.time(), chat))
            yield line(dict(done, files=source_files(done["text"], done["sources"])))
        except ModelError as e:
            st.run("INSERT INTO messages(chat_id,role,text,extra,created) VALUES(?,?,?,?,?)", (chat, "assistant", str(e), '{"failed": true}', time.time()))
            yield line({"type": "error", "text": str(e)})
        except GeneratorExit:
            stop.set()
            raise
        except Exception:
            log.exception("ask")
            yield line({"type": "error", "text": "Something went wrong while answering. Details are in data/logs/app.log."})
        finally:
            _asks.pop(token, None)

    return _Answer(events(), stop)


@app.post("/api/ask/stop")
def stop_ask(token: str = Body(..., embed=True)):
    if token in _asks:
        _asks[token].set()
    return {"ok": True}


@app.post("/api/messages/{mid}/feedback")
def feedback(mid: int, value: int = Body(...), correction: str = Body("")):
    """Good or corrected answers become training examples."""
    m = E.store.one("SELECT * FROM messages WHERE id=? AND role='assistant'", (mid,))
    if not m:
        raise HTTPException(404, "This answer does not exist any more")
    E.store.run("UPDATE messages SET feedback=? WHERE id=?", (max(-1, min(1, value)), mid))
    ex = json.loads(m["extra"])
    q = E.store.one("SELECT text FROM messages WHERE chat_id=? AND id<? AND role='user' ORDER BY id DESC LIMIT 1", (m["chat_id"], mid))
    answer = correction.strip() or (m["text"] if value > 0 else "")
    used = set(ex.get("used") or [])
    src = next((s for s in ex.get("sources", []) if s["n"] in used and s["kind"] != "calculated"), None)
    if answer and q and src and (value > 0 or correction.strip()):
        import re
        a = re.sub(r"\s*\[\d+\]", "", answer)
        E.store.run("DELETE FROM pairs WHERE question=? AND origin='feedback'", (q["text"],))
        E.store.run("INSERT INTO pairs(question,answer,passage,context,doc_id,chunk_id,origin,approved,created) VALUES(?,?,?,?,?,?,?,1,?)",
                    (q["text"], a, src["text"], src["context"], src["doc_id"], src["chunk_id"], "feedback", time.time()))
        return {"ok": True, "example": True}
    return {"ok": True, "example": False}


# -- fine-tuning ---------------------------------------------------------------------------------------
@app.get("/api/finetune")
def finetune():
    n = E.store.one("SELECT COUNT(*) total, COALESCE(SUM(approved),0) approved, COALESCE(SUM(passage<>''),0) passages FROM pairs")
    return {"ready": ftjobs.ready(), "pairs": n, "jobs": J.list() if not J.current else [J.current] + [j for j in J.list() if j["id"] != J.current["id"]],
            "active": {"embedding": E.plan["embedding"], "adapter": config.get("models.adapter")}, "tier": E.plan["tier"]}


@app.get("/api/pairs")
def pairs(offset: int = 0, limit: int = 50, q: str = ""):
    where, args = "", []
    if q.strip():
        where, args = " WHERE question LIKE ? OR answer LIKE ?", [f"%{q.strip()}%"] * 2
    return {"total": E.store.one("SELECT COUNT(*) n FROM pairs" + where, args)["n"],
            "items": E.store.all("SELECT * FROM pairs" + where + " ORDER BY id DESC LIMIT ? OFFSET ?", (*args, min(limit, 200), offset))}


@app.post("/api/pairs")
def save_pair(p: dict = Body(...)):
    q, a = str(p.get("question", "")).strip(), str(p.get("answer", "")).strip()
    if p.get("id") and set(p) <= {"id", "approved"}:
        E.store.run("UPDATE pairs SET approved=? WHERE id=?", (int(bool(p["approved"])), p["id"]))
        return {"ok": True}
    if not q or not a:
        raise ValueError("Enter a question and an answer")
    passage = str(p.get("passage", "")).strip()
    if p.get("id"):
        E.store.run("UPDATE pairs SET question=?,answer=?,passage=? WHERE id=?", (q, a, passage, p["id"]))
    else:
        E.store.run("INSERT INTO pairs(question,answer,passage,context,origin,approved,created) VALUES(?,?,?,'','manual',1,?)", (q, a, passage, time.time()))
    return {"ok": True}


@app.post("/api/pairs/delete")
def delete_pairs(ids: list[int] = Body([]), everything: bool = Body(False)):
    if everything:
        E.store.run("DELETE FROM pairs")
    for i in ids:
        E.store.run("DELETE FROM pairs WHERE id=?", (i,))
    return {"ok": True}


@app.get("/api/pairs/export")
def export_pairs(fmt: str = "jsonl"):
    fmt = "csv" if fmt == "csv" else "jsonl"
    return Response(ftdata.export(E.store, fmt), media_type="text/csv" if fmt == "csv" else "application/jsonl",
                    headers={"Content-Disposition": f"attachment; filename=training-examples.{fmt}"})


@app.post("/api/pairs/import")
async def import_pairs(file: UploadFile = File(...)):
    from .parsers.sheets import decode
    raw = await file.read()
    try:
        ok, bad = ftdata.import_text(E.store, decode(raw), file.filename or "")
    except (ValueError, KeyError) as e:
        raise ValueError(f"This file is not valid JSONL, JSON or CSV ({e})")
    return {"added": ok, "skipped": bad}


@app.post("/api/finetune/start")
def start_job(kind: str = Body(...), params: dict = Body({})):
    return J.start(kind, params)


@app.post("/api/finetune/stop")
def stop_job():
    J.stop()
    return {"ok": True}


@app.delete("/api/finetune/{jid}")
def delete_job(jid: int):
    J.delete(jid)
    return {"ok": True}


@app.post("/api/finetune/{jid}/use")
def use_job(jid: int):
    r = J.activate(jid)
    E.replan()
    E.store.touch()
    E.indexer.wake.set()
    return r


@app.post("/api/finetune/reset")
def reset_tuned():
    """Back to the original models."""
    config.update({"models.embedding": None, "models.adapter": None})
    E.replan()
    E.store.touch()
    E.indexer.wake.set()
    return {"ok": True}


@app.post("/api/shutdown")
def shutdown(request: Request):
    _is_local(request)
    threading.Timer(0.3, lambda: setattr(app.state.server, "should_exit", True)).start()
    return {"ok": True}


@app.get("/")
def index():
    return FileResponse(paths.WEB / "index.html")


app.mount("/static", StaticFiles(directory=paths.WEB), name="static")
