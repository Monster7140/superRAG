"""Finds the models in the models folder and matches them to this computer."""
from __future__ import annotations

import json
from pathlib import Path

import yaml

from . import config, gguf, hardware, paths

COMPUTE_MB = 700       # work buffers of the answer model
SEARCH_EXTRA_MB = 350  # work buffers of each search model


def _is_part(name: str) -> bool:
    """Split models are opened through part 1; the other parts must not be listed."""
    low = name.lower()
    return "-of-" in low and "-00001-of-" not in low


def _split_size(p: Path) -> int:
    if "-00001-of-" not in p.name:
        return p.stat().st_size
    return sum(x.stat().st_size for x in p.parent.glob(p.name.replace("-00001-of-", "-*-of-")))


def installed(kind: str) -> list[dict]:
    folder = paths.MODELS / kind
    out = []
    if not folder.is_dir():
        return out
    if kind == "finetune":
        for d in sorted(folder.iterdir()):
            cfg = d / "config.json"
            if d.is_dir() and cfg.exists():
                size = sum(f.stat().st_size for f in d.glob("*.safetensors"))
                try:
                    c = json.loads(cfg.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                arch = (c.get("architectures") or ["?"])[0]
                role = "search" if "embedding" in d.name.lower() else "answer"
                out.append({"file": d.name, "name": d.name, "arch": arch, "role": role,
                            "size_mb": size // 2**20, "ok": size > 0})
        return out
    if kind == "ocr":
        return [{"file": f.name, "name": f.stem, "size_mb": f.stat().st_size // 2**20, "ok": True}
                for f in sorted(folder.glob("*.onnx"))]
    for f in sorted(folder.glob("*.gguf")):
        if _is_part(f.name) or f.name.lower().startswith("mmproj"):
            continue
        item = {"file": f.name, "size_mb": _split_size(f) // 2**20}
        try:
            item.update({k: v for k, v in gguf.info(f).items() if k != "size_mb"}, ok=True)
        except (gguf.NotGGUF, OSError, ValueError, UnicodeError) as e:
            item.update(name=f.stem, ok=False, error=str(e))
        note = f.with_suffix(".json")
        if note.exists():  # written by fine-tuning
            try:
                item["tuned"] = json.loads(note.read_text(encoding="utf-8"))
            except ValueError:
                pass
        out.append(item)
    return out


def need_mb(m: dict, context: int) -> int:
    return round(m["size_mb"] + m.get("kv_bytes_per_token", 0) * context / 2**20 + COMPUTE_MB)


def catalog() -> dict:
    return yaml.safe_load((Path(__file__).parent / "catalog.yaml").read_text(encoding="utf-8"))


def suggestion(vram_mb: int) -> dict:
    t = hardware.tier(vram_mb)
    return [x for x in catalog()["tiers"] if x["vram_gb"] <= t][-1]


def backend(hw: dict) -> str:
    """The compute backend that is both wanted and present in runtime/."""
    want = config.get("hardware.backend")
    have = lambda b: any((paths.RUNTIME / b).rglob("llama-server*")) if (paths.RUNTIME / b).is_dir() else False
    order = [want] if want != "auto" else (["cuda"] if hw["vram_mb"] else []) + ["cpu", "vulkan"]
    for b in order + ["cpu"]:
        if have(b):
            return b
    raise FileNotFoundError(f"The model runner is missing. Expected llama-server in {paths.RUNTIME / order[0]}")


def auto_plan(hw: dict | None = None) -> dict:
    """Choose models and settings for this machine. Returns settings plus the reasons."""
    hw = hw or hardware.detect()
    try:
        be = backend(hw)
    except FileNotFoundError:
        be = "cuda" if hw["vram_mb"] else "cpu"
    on_gpu = be != "cpu" and hw["vram_mb"] > 0
    sug = suggestion(hw["vram_mb"] if on_gpu else 0)
    vals, why = {}, []

    def search_model(kind):
        wanted = config.get(f"models.{kind}")
        items = [m for m in installed(kind) if m["ok"]]
        if wanted != "auto":
            return next((m for m in items if m["file"] == wanted), None)
        plain = [m for m in items if not m.get("tuned")] or items
        return next((m for m in plain if m["file"] == sug[kind]["file"]), None) or min(plain, key=lambda m: m["size_mb"], default=None)

    emb, rer = search_model("embedding"), search_model("reranker")
    search_mb = sum(m["size_mb"] + SEARCH_EXTRA_MB for m in (emb, rer) if m)
    reserve = config.get("hardware.vram_reserve_mb")
    budget = (hw["vram_mb"] - reserve) if on_gpu else hw["ram_mb"] * 0.6 - search_mb
    llms = [m for m in installed("llm") if m["ok"]]
    wanted = config.get("models.llm")
    pool = [m for m in llms if m["file"] == wanted] if wanted != "auto" else llms
    # On a CPU a large model fits in memory but is too slow to use, so prefer small ones there.
    limit = 4500 if not on_gpu else 10**9
    fits = [m for m in pool if need_mb(m, 8192) + (search_mb if on_gpu else 0) <= budget and m["size_mb"] <= limit]
    search_gpu = on_gpu
    if on_gpu and not fits:  # small card: move the search models to the CPU
        fits = [m for m in pool if need_mb(m, 8192) <= budget]
        if fits:
            search_gpu = False
            why.append("Search models run on the CPU so that the answer model fits on the GPU.")
    llm = max(fits, key=lambda m: m["size_mb"], default=None)
    if not llm and pool:
        llm = min(pool, key=lambda m: m["size_mb"])
        why.append(f"{llm['file']} is larger than the free memory, so it runs partly on the CPU and will be slow.")
    vals["hardware.search_on_gpu"] = search_gpu

    ctx = 8192
    if llm:
        for c in (131072, 65536, 32768, 24576, 16384, 12288):
            used = need_mb(llm, c) + (search_mb if search_gpu else 0)
            if used <= budget - 300 and c <= (llm.get("context") or c) and c <= (32768 if hw["vram_mb"] < 23000 else 65536):
                ctx = c
                break
    if not on_gpu:
        ctx = min(ctx, 8192)
    vals["llm.context"] = ctx

    t = hardware.tier(hw["vram_mb"]) if on_gpu else 0
    rows = {  # rerank, final, dense, embed batch
        0: (12, 5, 40, 4), 6: (24, 6, 50, 8), 8: (32, 8, 60, 16), 12: (40, 10, 80, 32),
        16: (50, 12, 100, 32), 24: (80, 16, 150, 64), 48: (120, 24, 200, 128)}
    rr, fk, dk, eb = rows[max(k for k in rows if k <= t)]
    vals.update({"search.rerank_k": rr, "search.final_k": fk, "search.dense_k": dk, "search.keyword_k": dk, "index.embed_batch": eb})
    train = {  # llm batch, accumulation, max tokens, search batch
        0: (1, 8, 1024, 4), 6: (1, 8, 1024, 8), 8: (1, 8, 1280, 12), 12: (1, 8, 1536, 16),
        16: (2, 4, 2048, 32), 24: (2, 4, 4096, 64), 48: (4, 2, 8192, 128)}
    b, ga, ms, sb = train[max(k for k in train if k <= t)]
    vals.update({"train.batch": b, "train.grad_accum": ga, "train.max_seq": ms, "train.search_batch": sb})

    est = (need_mb(llm, ctx) if llm else 0) + (search_mb if search_gpu else 0)
    return {
        "settings": vals, "backend": be, "notes": why, "estimate_mb": est,
        "llm": llm["file"] if llm else None, "embedding": emb["file"] if emb else None,
        "reranker": rer["file"] if rer else None, "tier": t, "suggestion": sug,
    }


def apply_auto(hw: dict | None = None) -> dict:
    plan = auto_plan(hw)
    config.set_auto(plan["settings"])
    return plan


def path_of(kind: str, plan: dict) -> Path | None:
    name = plan.get(kind)
    return paths.MODELS / kind / name if name else None


def upgrades(hw: dict, plan: dict) -> list[dict]:
    """Suggested models for this machine that are not in the folder yet."""
    out = []
    for kind in ("llm", "embedding", "reranker"):
        s = plan["suggestion"][kind]
        have = {m["file"]: m for m in installed(kind)}
        out.append({"kind": kind, **s, "installed": s["file"] in have,
                    "url": f"https://huggingface.co/{s['repo']}/resolve/main/{s['file']}"})
    return out
