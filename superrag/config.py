"""Settings.

Each value is resolved in this order: what the user set, then what the hardware
detection chose, then the default below. Only the user's own changes are saved
(data/settings.yaml), so moving to a faster machine picks up new automatic values
by itself.
"""
from __future__ import annotations

import threading
from typing import Any

import yaml

from . import paths

# key: (default, type, group, label, help, extra)
SCHEMA: dict[str, tuple] = {
    # Models
    "models.llm": ("auto", "model:llm", "Models", "Answer model", "Writes the answers. 'auto' picks the best model in models/llm that fits this machine."),
    "models.embedding": ("auto", "model:embedding", "Models", "Search model", "Turns text into vectors. Changing it re-indexes your data."),
    "models.reranker": ("auto", "model:reranker", "Models", "Reranker", "Re-reads the best matches and orders them by relevance."),
    "models.adapter": ("none", "model:adapters", "Models", "Fine-tuned adapter", "LoRA adapter for the answer model, made on the Fine-tune page."),
    # Hardware
    "hardware.backend": ("auto", "choice", "Hardware", "Compute backend", "auto uses the NVIDIA GPU when there is one.", ["auto", "cuda", "vulkan", "cpu"]),
    "hardware.gpu_layers": (-1, "int", "Hardware", "GPU layers", "Layers of the answer model on the GPU. -1 = as many as fit.", [-1, 999]),
    "hardware.search_on_gpu": (True, "bool", "Hardware", "Search models on GPU", "Turn off to leave more GPU memory for the answer model."),
    "hardware.threads": (0, "int", "Hardware", "CPU threads", "0 = number of physical cores.", [0, 256]),
    "hardware.vram_reserve_mb": (1000, "int", "Hardware", "GPU memory to leave free (MB)", "Kept free for Windows and other programs.", [0, 16000]),
    # Generation
    "llm.context": (8192, "int", "Answers", "Context size (tokens)", "How much text the answer model can read at once.", [2048, 262144]),
    "llm.max_tokens": (1200, "int", "Answers", "Longest answer (tokens)", "", [64, 16384]),
    "llm.temperature": (0.1, "float", "Answers", "Temperature", "Low values keep answers close to the documents.", [0.0, 1.5]),
    "llm.thinking": (False, "bool", "Answers", "Think before answering", "Slower. Can help with multi-step questions."),
    "llm.flash_attention": (True, "bool", "Answers", "Flash attention", "Less GPU memory for long contexts."),
    # Retrieval
    "search.dense_k": (60, "int", "Search", "Candidates by meaning", "", [5, 500]),
    "search.keyword_k": (60, "int", "Search", "Candidates by keyword", "", [5, 500]),
    "search.rerank_k": (32, "int", "Search", "Candidates to rerank", "More is more accurate and slower.", [1, 300]),
    "search.final_k": (8, "int", "Search", "Passages given to the model", "", [1, 60]),
    "search.neighbors": (1, "int", "Search", "Neighbouring passages to add", "Adds the text around each match.", [0, 5]),
    "search.min_score": (0.05, "float", "Search", "Minimum relevance", "Below this, the app says the documents do not contain the answer.", [0.0, 1.0]),
    "search.expand_query": (True, "bool", "Search", "Rewrite questions", "Resolves follow-ups and also searches in the documents' other languages."),
    "search.tables": (True, "bool", "Search", "Calculate over tables", "Runs read-only queries on spreadsheets for totals, averages, filters and counts."),
    # Indexing
    "index.chunk_tokens": (420, "int", "Indexing", "Passage size (tokens)", "Changing it affects files indexed afterwards.", [100, 2000]),
    "index.overlap_tokens": (60, "int", "Indexing", "Passage overlap (tokens)", "", [0, 400]),
    "index.embed_batch": (16, "int", "Indexing", "Passages per batch", "", [1, 256]),
    "index.ocr": ("auto", "choice", "Indexing", "Text recognition (OCR)", "auto reads scans and pictures only where there is no usable text.", ["auto", "always", "off"]),
    "index.ocr_images": (True, "bool", "Indexing", "Read pictures inside pages", "Recognises text in large pictures on pages that also have normal text."),
    "index.ocr_dpi": (200, "int", "Indexing", "OCR resolution (dpi)", "", [100, 400]),
    # Fine-tuning
    "train.base_llm": ("auto", "model:finetune", "Fine-tuning", "Answer model to tune", "A model folder in models/finetune."),
    "train.quantize_4bit": (False, "bool", "Fine-tuning", "4-bit training (QLoRA)", "Fits bigger models, with some loss of quality."),
    "train.batch": (1, "int", "Fine-tuning", "Batch size (answer model)", "", [1, 64]),
    "train.grad_accum": (8, "int", "Fine-tuning", "Gradient accumulation", "", [1, 128]),
    "train.max_seq": (1536, "int", "Fine-tuning", "Longest example (tokens)", "", [256, 32768]),
    "train.epochs": (2, "int", "Fine-tuning", "Passes over the data", "", [1, 50]),
    "train.lr": (0.0001, "float", "Fine-tuning", "Learning rate (answer model)", "", [0.0, 0.1]),
    "train.lora_rank": (16, "int", "Fine-tuning", "LoRA rank", "", [2, 256]),
    "train.search_batch": (16, "int", "Fine-tuning", "Batch size (search model)", "", [2, 256]),
    "train.search_lr": (0.00005, "float", "Fine-tuning", "Learning rate (search model)", "", [0.0, 0.1]),
    # Server
    "server.host": ("127.0.0.1", "str", "Server", "Web address to listen on", "127.0.0.1 = this computer only. Any other address lets people on your network use the app without a password."),
    "server.port": (8765, "int", "Server", "Port", "Used after a restart.", [1024, 65535]),
}

_lock = threading.RLock()
_user: dict[str, Any] | None = None
_auto: dict[str, Any] = {}
_override: dict[str, Any] = {}


def _load() -> dict[str, Any]:
    global _user
    if _user is None:
        _user = {}
        if paths.SETTINGS.exists():
            raw = yaml.safe_load(paths.SETTINGS.read_text(encoding="utf-8")) or {}
            for k, v in raw.items():
                if k in SCHEMA:
                    try:
                        _user[k] = coerce(k, v)
                    except ValueError:
                        pass  # a hand-edited bad value falls back to the automatic one
    return _user


def coerce(key: str, value: Any) -> Any:
    if key not in SCHEMA:
        raise ValueError(f"Unknown setting: {key}")
    spec = SCHEMA[key]
    typ, extra = spec[1], spec[5] if len(spec) > 5 else None
    label = spec[3]
    if typ == "bool":
        if isinstance(value, str):
            return value.strip().lower() in ("1", "true", "yes", "on")
        return bool(value)
    if typ in ("int", "float"):
        try:
            value = int(value) if typ == "int" else float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{label} must be a number")
        if extra and not extra[0] <= value <= extra[1]:
            raise ValueError(f"{label} must be between {extra[0]} and {extra[1]}")
        return value
    value = str(value).strip()
    if typ == "choice" and value not in extra:
        raise ValueError(f"{label} must be one of {', '.join(extra)}")
    if typ.startswith("model:") and ("/" in value or "\\" in value or ".." in value):
        raise ValueError(f"{label} must be a name in the models folder")
    if not value:
        raise ValueError(f"{label} cannot be empty")
    return value


def set_auto(values: dict[str, Any]):
    with _lock:
        _auto.clear()
        _auto.update({k: v for k, v in values.items() if k in SCHEMA})


def set_override(key: str, value: Any):
    """A value from the command line. It wins over everything and is never saved."""
    _override[key] = coerce(key, value)


def get(key: str) -> Any:
    with _lock:
        if key in _override:
            return _override[key]
        user = _load()
        if key in user:
            return user[key]
        if key in _auto:
            return _auto[key]
        return SCHEMA[key][0]


def update(changes: dict[str, Any]):
    """Save changes. A value of None goes back to automatic."""
    with _lock:
        user = dict(_load())
        for k, v in changes.items():
            if k not in SCHEMA:
                raise ValueError(f"Unknown setting: {k}")
            if v is None:
                user.pop(k, None)
            else:
                user[k] = coerce(k, v)
        paths.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        tmp = paths.SETTINGS.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump(user, allow_unicode=True, sort_keys=True), encoding="utf-8")
        tmp.replace(paths.SETTINGS)
        _user.clear()
        _user.update(user)


def reload():
    global _user
    with _lock:
        _user = None


def describe() -> list[dict]:
    with _lock:
        user = _load()
        out = []
        for k, spec in SCHEMA.items():
            out.append({
                "key": k, "type": spec[1], "group": spec[2], "label": spec[3], "help": spec[4],
                "extra": spec[5] if len(spec) > 5 else None,
                "value": get(k), "auto": _auto.get(k, spec[0]), "changed": k in user,
            })
        return out
