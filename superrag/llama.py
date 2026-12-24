"""Runs the models. Each one is a llama.cpp server process that only this app can reach."""
from __future__ import annotations

import atexit
import json
import math
import os
import secrets
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import Iterator

import httpx

from . import config, gguf, paths


class ModelError(RuntimeError):
    """A problem the user can act on. The text is shown as it is."""


if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    class _Basic(ctypes.Structure):
        _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                    ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", wintypes.DWORD),
                    ("f", ctypes.c_size_t), ("g", wintypes.DWORD), ("h", wintypes.DWORD)]

    class _Extended(ctypes.Structure):
        _fields_ = [("Basic", _Basic), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.CreateJobObjectW.restype = wintypes.HANDLE
    _k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    _k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    _k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _job = _k32.CreateJobObjectW(None, None)
    _ext = _Extended()
    _ext.Basic.LimitFlags = 0x2000  # KILL_ON_JOB_CLOSE: Windows ends the models if the app dies
    _k32.SetInformationJobObject(_job, 9, ctypes.byref(_ext), ctypes.sizeof(_ext))

    def _tie(proc):
        _k32.AssignProcessToJobObject(_job, int(proc._handle))

    _popen_extra = {"creationflags": 0x08000000}
else:
    def _tie(proc):
        pass

    def _die_with_parent():
        try:
            import ctypes
            ctypes.CDLL("libc.so.6").prctl(1, 15)
        except OSError:
            pass

    _popen_extra = {"preexec_fn": _die_with_parent}


def spawn(cmd, **kw) -> subprocess.Popen:
    p = subprocess.Popen(cmd, **_popen_extra, **kw)
    _tie(p)
    return p


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def binary(backend: str, name="llama-server") -> Path:
    exe = name + (".exe" if os.name == "nt" else "")
    for p in sorted((paths.RUNTIME / backend).rglob(exe)):
        return p
    raise ModelError(f"The model runner is missing: {paths.RUNTIME / backend / exe}")


class Server:
    def __init__(self, role: str):
        self.role = role
        self.proc: subprocess.Popen | None = None
        self.key = secrets.token_hex(16)
        self.signature = None
        self.state = "stopped"
        self.error = ""
        self.lock = threading.RLock()
        self.client = httpx.Client(timeout=httpx.Timeout(600, connect=10), trust_env=False)
        self.url = ""

    @property
    def log(self) -> Path:
        return paths.LOGS / f"{self.role}.log"

    def start(self, backend: str, model: Path, args: list[str]):
        sig = (backend, str(model), model.stat().st_mtime, tuple(args))
        with self.lock:
            if self.proc and self.proc.poll() is None and self.signature == sig:
                return
            self.stop()
            self.state, self.error = "loading", ""
            port = _free_port()
            exe = binary(backend)
            # A model path with non-English letters breaks some Windows builds, so start the
            # process inside the model's folder and pass only the file name.
            cmd = [str(exe), "-m", model.name, "--host", "127.0.0.1", "--port", str(port),
                   "--offline", "--no-webui", *args]
            env = dict(os.environ, LLAMA_API_KEY=self.key)
            if os.name != "nt":
                env["LD_LIBRARY_PATH"] = f"{exe.parent}:{env.get('LD_LIBRARY_PATH', '')}"
            paths.LOGS.mkdir(parents=True, exist_ok=True)
            with open(self.log, "wb") as log:
                self.proc = spawn(cmd, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                  cwd=str(model.parent), env=env)
            self.url = f"http://127.0.0.1:{port}"
            self.client.headers["Authorization"] = f"Bearer {self.key}"
            deadline = time.time() + 600
            while time.time() < deadline:
                if self.proc.poll() is not None:
                    self._fail()
                try:
                    if self.client.get(self.url + "/health", timeout=3).status_code == 200:
                        self.signature, self.state = sig, "ready"
                        return
                except httpx.HTTPError:
                    pass
                time.sleep(0.2)
            self.stop()
            self._fail("The model took longer than 10 minutes to load.")

    def _fail(self, text=""):
        tail = ""
        try:
            tail = self.log.read_text(encoding="utf-8", errors="replace")[-6000:]
        except OSError:
            pass
        low = tail.lower()
        if not text:
            if "out of memory" in low or "failed to allocate" in low or "bad alloc" in low:
                text = "There is not enough memory for this model. Choose a smaller model or a smaller context on the Settings page."
            elif "unknown model architecture" in low:
                text = "This model is too new for the installed model runner. Update the files in the runtime folder."
            elif not tail.strip():
                text = "The model runner did not start. Check that the runtime folder is complete and that antivirus software did not remove files from it."
            else:
                errs = [x for x in tail.splitlines() if " E " in x or "error" in x.lower()]
                text = "The model did not load: " + (errs[-1].strip() if errs else tail.strip().splitlines()[-1])
        self.state, self.error, self.proc, self.signature = "error", text, None, None
        raise ModelError(text)

    def stop(self):
        with self.lock:
            p, self.proc, self.signature = self.proc, None, None
            if p and p.poll() is None:
                p.terminate()
                try:
                    p.wait(10)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(10)
            self.state = "stopped"

    def post(self, path: str, body: dict) -> dict:
        try:
            r = self.client.post(self.url + path, json=body)
        except httpx.HTTPError as e:
            if self.proc and self.proc.poll() is not None:
                self._fail()
            raise ModelError(f"The {self.role} model stopped responding ({type(e).__name__}).")
        if r.status_code != 200:
            try:
                msg = r.json()["error"]["message"]
            except (ValueError, KeyError, TypeError):
                msg = r.text[:300]
            raise ModelError(f"The {self.role} model reported: {msg}")
        return r.json()


def _sigmoid(x: float) -> float:
    return 1 / (1 + math.exp(-max(-60.0, min(60.0, x))))


class Models:
    """The three models, started when first needed and restarted when settings change."""

    def __init__(self, plan_fn):
        self.plan_fn = plan_fn
        self.servers = {r: Server(r) for r in ("llm", "embedding", "reranker")}
        self.paused = ""  # reason, while fine-tuning uses the GPU
        self.adapter = None  # overrides the setting, for before/after tests
        atexit.register(self.stop)

    def stop(self):
        for s in self.servers.values():
            s.stop()

    def pause(self, reason: str):
        self.paused = reason
        self.stop()

    def resume(self):
        self.paused = ""

    def _threads(self) -> list[str]:
        n = config.get("hardware.threads")
        if not n:
            import psutil
            n = psutil.cpu_count(logical=False) or 4
        return ["-t", str(n)]

    def ensure(self, role: str) -> Server:
        if self.paused:
            raise ModelError(self.paused)
        plan = self.plan_fn()
        srv = self.servers[role]
        name = plan.get(role)
        if not name:
            where = paths.MODELS / role
            raise ModelError(f"No usable model in {where}. Copy a .gguf model file into that folder.")
        model = paths.MODELS / role / name
        if not model.exists():
            raise ModelError(f"The model file is missing: {model}")
        be = plan["backend"]
        if role == "llm":
            ctx = config.get("llm.context")
            args = ["-c", str(ctx), "-np", "1", "--cache-ram", "256", "-fitt", str(max(256, config.get("hardware.vram_reserve_mb") // 2)),
                    "-fa", "on" if config.get("llm.flash_attention") else "off", *self._threads()]
            ngl = config.get("hardware.gpu_layers")
            if ngl >= 0:
                args += ["-ngl", str(ngl)]
            ad = self.adapter or config.get("models.adapter")
            if ad and ad != "none":
                p = paths.MODELS / "adapters" / ad
                if p.exists() and adapter_fits(p, model):
                    args += ["--lora", os.path.relpath(p, model.parent)]
            # The search models load first, so the answer model sees the memory that is really left.
        else:
            batch = "2048"
            args = ["-c", "8192", "-b", batch, "-ub", batch, "-np", "4", "-kvu", *self._threads()]
            args += ["--embedding"] if role == "embedding" else ["--reranking"]
            args += ["-ngl", "999" if config.get("hardware.search_on_gpu") and be != "cpu" else "0"]
            if be != "cpu" and not config.get("hardware.search_on_gpu"):
                args += ["-dev", "none"]
        srv.start(be, model, args)
        return srv

    # -- embeddings -------------------------------------------------------
    def embedding_style(self) -> tuple[str, str]:
        """Text the model expects before a question and before a passage."""
        name = (self.plan_fn().get("embedding") or "").lower()
        if "qwen3" in name:
            return "Instruct: Given a question, retrieve passages from work documents that answer it\nQuery:", ""
        if "embeddinggemma" in name:
            return "task: search result | query: ", "title: none | text: "
        if "e5" in name:
            return "query: ", "passage: "
        return "", ""

    def embed(self, texts: list[str], query=False):
        import numpy as np
        pre = self.embedding_style()[0 if query else 1]
        srv = self.ensure("embedding")
        out, bs = [], config.get("index.embed_batch")
        for i in range(0, len(texts), bs):
            body = {"input": [pre + t for t in texts[i:i + bs]]}
            data = srv.post("/v1/embeddings", body)["data"]
            out += [d["embedding"] for d in sorted(data, key=lambda d: d["index"])]
        v = np.asarray(out, dtype=np.float32)
        return v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9)

    # -- reranking --------------------------------------------------------
    def rerank(self, query: str, docs: list[str]) -> list[float]:
        srv = self.ensure("reranker")
        res = srv.post("/v1/rerank", {"query": query, "documents": docs, "top_n": len(docs)})["results"]
        scores = [0.0] * len(docs)
        for r in res:
            scores[r["index"]] = float(r["relevance_score"])
        if "bge" in (self.plan_fn().get("reranker") or "").lower() or any(s < 0 or s > 1 for s in scores):
            scores = [_sigmoid(s) for s in scores]
        return scores

    # -- chat -------------------------------------------------------------
    def count_tokens(self, text: str) -> int:
        return len(self.ensure("llm").post("/tokenize", {"content": text})["tokens"])

    def _body(self, messages, **kw) -> dict:
        think = kw.pop("thinking", False)
        return {"messages": messages, "temperature": config.get("llm.temperature"), "top_p": 0.9,
                "max_tokens": config.get("llm.max_tokens"), "cache_prompt": True,
                "chat_template_kwargs": {"enable_thinking": think}, **kw}

    def chat(self, messages, **kw) -> str:
        srv = self.ensure("llm")
        r = srv.post("/v1/chat/completions", self._body(messages, **kw))
        return r["choices"][0]["message"].get("content") or ""

    def chat_json(self, messages, schema: dict, **kw) -> dict:
        """An answer that is guaranteed to follow a JSON schema (the runner enforces it)."""
        kw.setdefault("temperature", 0.0)
        rf = {"type": "json_schema", "json_schema": {"name": "out", "schema": schema, "strict": True}}
        text = self.chat(messages, response_format=rf, **kw)
        try:
            return json.loads(text)
        except ValueError:
            return {}  # cut off at max_tokens; callers have a fallback

    def stream(self, messages, stop_event=None, **kw) -> Iterator[tuple[str, str]]:
        srv = self.ensure("llm")
        body = self._body(messages, stream=True, **kw)
        try:
            with srv.client.stream("POST", srv.url + "/v1/chat/completions", json=body) as r:
                if r.status_code != 200:
                    r.read()
                    raise ModelError(f"The answer model reported: {r.text[:300]}")
                for line in r.iter_lines():
                    if stop_event is not None and stop_event.is_set():
                        return
                    if not line.startswith("data: ") or line == "data: [DONE]":
                        continue
                    ev = json.loads(line[6:])
                    if "error" in ev:
                        raise ModelError(f"The answer model reported: {ev['error'].get('message', '')}")
                    for c in ev.get("choices", []):
                        d = c.get("delta", {})
                        if d.get("reasoning_content"):
                            yield "thinking", d["reasoning_content"]
                        if d.get("content"):
                            yield "text", d["content"]
        except httpx.HTTPError as e:
            if srv.proc and srv.proc.poll() is not None:
                srv._fail()
            raise ModelError(f"The answer model stopped responding ({type(e).__name__}).")


def adapter_fits(adapter: Path, model: Path) -> bool:
    """An adapter only works with the model family and size it was trained on."""
    note = adapter.with_suffix(".json")
    try:
        want = json.loads(note.read_text(encoding="utf-8"))
        have = gguf.info(model)
        return want["arch"] == have["arch"] and want["dim"] == have["dim"] and want["layers"] == have["layers"]
    except (OSError, ValueError, KeyError):
        return True  # no note: let the runner decide
