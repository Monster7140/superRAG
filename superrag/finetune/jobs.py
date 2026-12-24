"""Runs fine-tuning jobs one at a time: examples, training, conversion and before/after tests."""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import random
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np

from .. import config, hardware, models as mdl, paths
from ..llama import spawn
from ..text import search_terms
from . import data

log = logging.getLogger("superrag")
SRC = Path(__file__).resolve().parent


class Stopped(Exception):
    pass


def ready() -> dict:
    """What fine-tuning needs, and what is missing."""
    missing = [m for m in ("torch", "transformers", "peft", "safetensors", "gguf") if importlib.util.find_spec(m) is None]
    conv = paths.RUNTIME / "convert" / "convert_hf_to_gguf.py"
    return {"packages": not missing, "missing": missing, "converter": conv.exists(), "gpu": bool(hardware.gpus()),
            "bases": mdl.installed("finetune")}


class Jobs:
    def __init__(self, engine):
        self.e = engine
        self.lock = threading.Lock()
        self.current: dict | None = None
        self.proc: subprocess.Popen | None = None
        self._stop = threading.Event()
        for j in self.list():
            if j["status"] == "running":
                j.update(status="error", error="The app closed while this was running")
                self._save(j)

    # -- records ----------------------------------------------------------
    def _file(self, jid) -> Path:
        return paths.JOBS / str(int(jid)) / "job.json"

    def _save(self, j):
        f = self._file(j["id"])
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_text(json.dumps(j, ensure_ascii=False), encoding="utf-8")
        for _ in range(5):
            try:
                tmp.replace(f)
                return
            except PermissionError:  # Windows: a reader has the file open
                time.sleep(0.05)

    def list(self) -> list[dict]:
        out = []
        for f in paths.JOBS.glob("*/job.json"):
            try:
                out.append(json.loads(f.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        return sorted(out, key=lambda j: -j["id"])

    def get(self, jid) -> dict | None:
        cur = self.current
        if cur and cur["id"] == int(jid):
            return cur
        f = self._file(jid)
        return json.loads(f.read_text(encoding="utf-8")) if f.exists() else None

    def delete(self, jid):
        if self.current and self.current["id"] == int(jid):
            raise ValueError("Stop this job first")
        shutil.rmtree(self._file(jid).parent, ignore_errors=True)

    # -- running ------------------------------------------------------------
    def start(self, kind: str, params: dict) -> dict:
        fn = {"generate": self._generate, "search": self._search, "answer": self._answer}.get(kind)
        if not fn:
            raise ValueError("Unknown job")
        if kind != "generate":
            r = ready()
            if not r["packages"]:
                raise ValueError("The fine-tuning packages are not installed (" + ", ".join(r["missing"]) + "). Run install-finetune from the scripts folder.")
            if not r["converter"]:
                raise ValueError("The model converter is missing from runtime/convert")
        with self.lock:
            if self.current:
                raise ValueError("Another job is running. Wait for it, or stop it first.")
            jid = max([j["id"] for j in self.list()], default=0) + 1
            j = {"id": jid, "kind": kind, "params": params, "status": "running", "stage": "Starting", "progress": 0.0,
                 "created": time.time(), "loss": [], "result": None, "error": "", "note": ""}
            self.current = j
            self._stop.clear()
            self._save(j)
        threading.Thread(target=self._run, args=(j, fn), daemon=True, name=f"job-{jid}").start()
        return j

    def stop(self):
        self._stop.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def _run(self, j, fn):
        try:
            fn(j)
            j.update(status="done", stage="Finished", progress=1.0)
        except Stopped:
            j.update(status="stopped", stage="Stopped")
        except Exception as e:
            if self._stop.is_set():
                j.update(status="stopped", stage="Stopped")
            else:
                if not isinstance(e, (ValueError, RuntimeError)):
                    log.exception("job %s", j["id"])
                j.update(status="error", error=str(e) or type(e).__name__)
        finally:
            self.proc = None
            self.e.models.resume()
            self.e.indexer.hold = False
            self.e.indexer.wake.set()
            j["finished"] = time.time()
            self._save(j)
            self.current = None

    def _check(self):
        if self._stop.is_set():
            raise Stopped

    def _stage(self, j, text, progress=None):
        self._check()
        j["stage"] = text
        if progress is not None:
            j["progress"] = progress
        self._save(j)

    def _generate(self, j):
        p = j["params"]
        self._stage(j, "Writing questions from your documents")

        def report(x, note):
            j.update(progress=x, note=note)

        n = data.generate(self.e.store, self.e.models, int(p.get("count", 200)), p.get("collections"), int(p.get("per_passage", 2)), report, self._stop.is_set)
        j["result"] = {"made": n}

    def _free_gpu(self):
        self.e.indexer.hold = True
        self.e.models.pause("Fine-tuning is using the graphics card. Answers are available again when it finishes.")

    def _train(self, j, script, lo, hi):
        """Run a training script and follow its progress lines."""
        folder = self._file(j["id"]).parent
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false", PYTHONUTF8="1",
                   PYTORCH_CUDA_ALLOC_CONF="expandable_segments:True" if os.name != "nt" else "")
        last = []
        with open(folder / "train.log", "w", encoding="utf-8") as lf:
            self.proc = spawn([sys.executable, "-u", str(SRC / script), str(folder)], stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=env, text=True, encoding="utf-8", errors="replace")
            for line in self.proc.stdout:
                lf.write(line)
                if line.startswith("@@"):
                    m = json.loads(line[2:])
                    if "stage" in m:
                        j["stage"] = m["stage"]
                        j["device"] = m.get("device", j.get("device", ""))
                        if m.get("dropped"):
                            j["note"] = f"{m['dropped']} long examples were left out"
                    if "loss" in m:
                        j["loss"].append([m["step"], m["loss"]])
                        j.update(progress=lo + (hi - lo) * m["step"] / m["steps"], step=m["step"], steps=m["steps"], left=m["left"], gpu_mb=m["gpu_mb"])
                    if len(j["loss"]) % 10 == 0:
                        self._save(j)
                elif line.strip():
                    last = (last + [line.strip()])[-40:]
        code = self.proc.wait()
        self._check()
        if code:
            text = "\n".join(last)
            if "out of memory" in text.lower():
                raise RuntimeError("The graphics card ran out of memory. Lower the batch size or the longest example, or choose a smaller model.")
            raise RuntimeError(f"Training stopped: {last[-1] if last else code}. Details are in data/finetune/{j['id']}/train.log.")

    def _convert(self, j, script, args):
        folder = self._file(j["id"]).parent
        conv = paths.RUNTIME / "convert" / script
        with open(folder / "convert.log", "w", encoding="utf-8") as lf:
            self.proc = spawn([sys.executable, str(conv), *map(str, args)], stdout=lf, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                              env=dict(os.environ, PYTHONUTF8="1", HF_HUB_OFFLINE="1"), cwd=str(conv.parent))
            code = self.proc.wait()
        self._check()
        if code:
            tail = (folder / "convert.log").read_text(encoding="utf-8", errors="replace").strip().splitlines()
            raise RuntimeError(f"The tuned model could not be converted: {tail[-1] if tail else code}")

    def _base(self, name, role) -> Path:
        items = [m for m in mdl.installed("finetune") if m["role"] == role and m["ok"]]
        if name and name != "auto":
            items = [m for m in items if m["file"] == name]
        if not items:
            raise ValueError(f"No {'search' if role == 'search' else 'answer'} model for training in models/finetune. "
                             "Training needs the original model folder (safetensors), not the GGUF file.")
        if role == "answer" and len(items) > 1:  # the largest one that can be trained on this card
            vram = self.e.plan["tier"] * 1024
            factor = 0.45 if config.get("train.quantize_4bit") else 1.15
            fit = [m for m in items if m["size_mb"] * factor + 1500 < vram]
            items = [max(fit, key=lambda m: m["size_mb"])] if fit else [min(items, key=lambda m: m["size_mb"])]
        return paths.MODELS / "finetune" / items[0]["file"]

    @staticmethod
    def _name(params, default):
        n = re.sub(r"[^\w\-. ]", "", str(params.get("name") or "")).strip(" .") or default
        return n[:60]

    # -- search model ---------------------------------------------------------
    def _search(self, j):
        p, e = j["params"], self.e
        folder = self._file(j["id"]).parent
        base = self._base(p.get("base"), "search")
        train, test = data.load(e.store)
        train, test = [r for r in train if r["passage"]], [r for r in test if r["passage"]]
        if len(train) < 16 or len(test) < 3:
            raise ValueError(f"Training needs at least 20 approved examples with a passage. There are {len(train) + len(test)}.")
        self._stage(j, "Testing the current search model", 0.02)
        pool = self._pool(test)
        cur_dir_model = e.plan["embedding"]
        # Difficult wrong answers: passages the current model confuses with the right one.
        vec_p = e.models.embed([t for t in pool])
        before = self._recall(e.models.embed([r["question"] for r in test], query=True), vec_p, pool, test)
        tr_pass = list(dict.fromkeys(self._text(r) for r in train))
        V = e.models.embed(tr_pass)
        Q = e.models.embed([r["question"] for r in train], query=True)
        rows = []
        for r, q in zip(train, Q):
            t = self._text(r)
            order = np.argsort(-(V @ q))[:12]
            near = [tr_pass[i] for i in order if tr_pass[i] != t][:6]
            rows.append({"question": r["question"], "passage": t, "negatives": near[1:]})  # the closest may also be right
        (folder / "train.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        (folder / "train.json").write_text(json.dumps({
            "base": str(base), "rank": config.get("train.lora_rank"), "batch": config.get("train.search_batch"), "micro": 4,
            "epochs": int(p.get("epochs") or config.get("train.epochs")), "lr": config.get("train.search_lr"),
            "max_seq": min(768, config.get("train.max_seq")),
            "query_prefix": "Instruct: Given a question, retrieve passages from work documents that answer it\nQuery:"}), encoding="utf-8")
        self._free_gpu()
        self._train(j, "train_search.py", 0.1, 0.75)
        self._stage(j, "Converting the tuned model", 0.78)
        name = self._name(p, f"tuned-{time.strftime('%Y%m%d-%H%M')}")
        out = paths.MODELS / "embedding" / f"qwen3-embedding-{name}-{j['id']}.gguf"
        tmp = folder / "model.gguf"
        self._convert(j, "convert_hf_to_gguf.py", [folder / "merged", "--outfile", tmp, "--outtype", "q8_0"])
        shutil.move(str(tmp), str(out))
        shutil.rmtree(folder / "merged", ignore_errors=True)
        try:
            self._stage(j, "Testing the tuned search model", 0.85)
            e.models.resume()
            from ..llama import Models
            e.models.stop()
            trial = Models(lambda: dict(e.plan, embedding=out.name))
            try:
                after = self._recall(trial.embed([r["question"] for r in test], query=True), trial.embed(pool), pool, test)
            finally:
                trial.stop()
        except Exception:
            out.unlink(missing_ok=True)
            raise
        better = (after["mrr"], after["top5"]) >= (before["mrr"], before["top5"]) and after["mrr"] > before["mrr"]
        out.with_suffix(".json").write_text(json.dumps({"name": name, "base": base.name, "job": j["id"], "before": before, "after": after}), encoding="utf-8")
        j["result"] = {"kind": "embedding", "file": out.name, "before": before, "after": after, "better": better, "tested": len(test),
                       "pool": len(pool), "compared_with": cur_dir_model, "train": len(train)}

    @staticmethod
    def _text(r) -> str:
        return (r["context"] + "\n" if r["context"] else "") + r["passage"]

    def _pool(self, test) -> list[str]:
        """The right passages, hidden among up to 1,500 others from the documents."""
        pool = list(dict.fromkeys(self._text(r) for r in test))
        rows = self.e.store.all("SELECT text,context FROM chunks")
        random.Random(3).shuffle(rows)
        limit = 1500 if self.e.plan["backend"] != "cpu" else 200
        have = set(pool)
        for r in rows:
            t = r["context"] + "\n" + r["text"]
            if len(pool) >= limit:
                break
            if t not in have:
                have.add(t)
                pool.append(t)
        return pool

    def _recall(self, Q, V, pool, test) -> dict:
        where = {t: i for i, t in enumerate(pool)}
        ranks = [int((V @ q > (V @ q)[where[self._text(r)]]).sum()) + 1 for q, r in zip(Q, test)]
        n = len(ranks)
        return {"top1": round(sum(r == 1 for r in ranks) / n, 4), "top5": round(sum(r <= 5 for r in ranks) / n, 4),
                "mrr": round(sum(1 / r for r in ranks) / n, 4)}

    # -- answer model -----------------------------------------------------------
    def _answer(self, j):
        p, e = j["params"], self.e
        folder = self._file(j["id"]).parent
        base = self._base(p.get("base") or config.get("train.base_llm"), "answer")
        train, test = data.load(e.store)
        train, test = [r for r in train if r["passage"]], [r for r in test if r["passage"]]
        if len(train) < 16 or len(test) < 3:
            raise ValueError(f"Training needs at least 20 approved examples with a passage. There are {len(train) + len(test)}.")
        cfg = json.loads((base / "config.json").read_text(encoding="utf-8"))
        dim = cfg.get("hidden_size") or cfg.get("text_config", {}).get("hidden_size")
        layers = cfg.get("num_hidden_layers") or cfg.get("text_config", {}).get("num_hidden_layers")
        partner = next((m for m in sorted(mdl.installed("llm"), key=lambda m: m["file"] != e.plan["llm"])
                        if m["ok"] and m["dim"] == dim and m["layers"] == layers), None)
        if not partner:
            raise ValueError(f"The adapter for {base.name} needs the GGUF version of the same model in models/llm. Add it first.")
        rng = random.Random(5)
        limit = config.get("train.max_seq")
        rows = [{"messages": data.messages(r, train, rng, limit=limit)} for r in train]
        rows += [{"messages": data.messages(r, train, rng, absent=True, limit=limit)} for r in rng.sample(train, max(1, len(train) // 7))]
        (folder / "train.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
        (folder / "train.json").write_text(json.dumps({
            "base": str(base), "rank": config.get("train.lora_rank"), "batch": config.get("train.batch"), "accum": config.get("train.grad_accum"),
            "epochs": int(p.get("epochs") or config.get("train.epochs")), "lr": config.get("train.lr"),
            "max_seq": config.get("train.max_seq"), "four_bit": config.get("train.quantize_4bit")}), encoding="utf-8")
        probe = [data.messages(r, train, rng) for r in test[:24]]
        self._stage(j, "Testing the current answer model", 0.03)
        from ..llama import Models
        before = self._score(Models(lambda: dict(e.plan, llm=partner["file"])), probe, adapter="none")
        self._free_gpu()
        self._train(j, "train_answer.py", 0.12, 0.8)
        self._stage(j, "Converting the adapter", 0.82)
        name = self._name(p, f"tuned-{time.strftime('%Y%m%d-%H%M')}")
        out = paths.MODELS / "adapters" / f"{name}-{j['id']}.gguf"
        self._convert(j, "convert_lora_to_gguf.py", ["--base", base, "--outfile", out, "--outtype", "f16", folder / "adapter"])
        meta = {"name": name, "base": base.name, "llm": partner["file"], "job": j["id"], "arch": partner["arch"], "dim": dim, "layers": layers}
        out.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
        try:
            self._stage(j, "Testing the tuned answer model", 0.86)
            e.models.resume()
            after = self._score(Models(lambda: dict(e.plan, llm=partner["file"])), probe, adapter=out.name)
        except Exception:
            out.unlink(missing_ok=True)
            out.with_suffix(".json").unlink(missing_ok=True)
            raise
        out.with_suffix(".json").write_text(json.dumps(dict(meta, before=before, after=after)), encoding="utf-8")
        j["result"] = {"kind": "adapter", "file": out.name, "llm": partner["file"], "before": before, "after": after,
                       "better": after["match"] > before["match"], "tested": len(probe), "train": len(rows)}

    def _score(self, m, probe, adapter) -> dict:
        """How close the answers are to the approved ones, and how often the right source is cited."""
        self.e.models.stop()  # two answer models do not fit on one card
        m.adapter = adapter
        f1 = cited = 0.0
        try:
            for msgs in probe:
                self._check()
                got = m.chat(msgs[:-1], temperature=0.0, max_tokens=400)
                a, b = set(search_terms(re.sub(r"\[\d+\]", "", got))), set(search_terms(re.sub(r"\[\d+\]", "", msgs[-1]["content"])))
                both = len(a & b)
                f1 += 2 * both / (len(a) + len(b)) if both else 0
                cited += re.findall(r"\[\d+\]", msgs[-1]["content"])[-1] in got
        finally:
            m.stop()
        return {"match": round(f1 / len(probe), 4), "cited": round(cited / len(probe), 4)}

    def activate(self, jid) -> dict:
        j = self.get(jid)
        r = (j or {}).get("result") or {}
        if r.get("kind") == "embedding":
            config.update({"models.embedding": r["file"]})
        elif r.get("kind") == "adapter":
            config.update({"models.adapter": r["file"], "models.llm": r["llm"]})
        else:
            raise ValueError("This job has no model to use")
        return r
