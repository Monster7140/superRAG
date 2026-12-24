"""Training examples made from the user's own documents."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import re
import time

from ..engine import SYSTEM
from ..text import LANGUAGE_NAMES, clean, language, tokens

MAKE = """You prepare exam questions about work documents. Read the passage and return JSON.
- "questions": {n} different questions that a colleague could ask, and that this passage alone answers. Name the subject in each question: never write "this passage", "the document" or "the table". Write them the way people really ask, with different wording from the passage.
- "answers": for each question, a short and complete answer that uses only the passage. Copy numbers, names and dates exactly.
- "usable": true for normal text or data; false only if the passage is nothing but a list of headings, a page of contents, a signature or damaged text.
Write in {language}."""

SCHEMA = {"type": "object", "additionalProperties": False, "required": ["questions", "answers", "usable"], "properties": {
    "questions": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    "answers": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    "usable": {"type": "boolean"}}}


def generate(store, models, count: int, collections, per_passage: int, report, stopped) -> int:
    docs = store.scope(collections)
    have = {r["chunk_id"] for r in store.all("SELECT DISTINCT chunk_id FROM pairs WHERE chunk_id IS NOT NULL")}
    pool: dict[int, list[dict]] = {}
    for r in store.all("SELECT id,doc_id,text,context,lang FROM chunks"):
        if r["doc_id"] in docs and r["id"] not in have and tokens(r["text"]) >= 40:
            pool.setdefault(r["doc_id"], []).append(r)
    if not pool:
        raise ValueError("There are no unused passages. Add documents on the Data page first.")
    # Take passages from each document in turn, so that one long file does not dominate.
    for v in pool.values():
        random.shuffle(v)
    queue = []
    while any(pool.values()):
        for v in pool.values():
            if v:
                queue.append(v.pop())
    made = 0
    for r in queue:
        if made >= count or stopped():
            break
        lang = LANGUAGE_NAMES.get(r["lang"], "the language of the passage")
        out = models.chat_json(
            [{"role": "system", "content": MAKE.format(n=per_passage, language=lang)},
             {"role": "user", "content": f"File and section: {r['context']}\n\nPassage:\n{r['text']}"}], SCHEMA, max_tokens=900, temperature=0.4)
        if not out.get("usable"):
            continue
        for q, a in zip(out.get("questions", []), out.get("answers", [])):
            q, a = clean(q), clean(a)
            if len(q) < 6 or not a or made >= count or re.search(r"\b(this|the) (passage|document|text|table)\b|이 (문서|글|표|지문)", q, re.I):
                continue
            store.run("INSERT INTO pairs(question,answer,passage,context,doc_id,chunk_id,origin,approved,created) VALUES(?,?,?,?,?,?,?,?,?)",
                      (q, a, r["text"], r["context"], r["doc_id"], r["id"], "generated", 1, time.time()))
            made += 1
        report(min(1.0, made / count), f"{made} of {count} examples")
    if not made and not stopped():
        raise ValueError("The answer model could not write examples from these documents. Try a larger answer model, or add documents with more text.")
    return made


def held_out(question: str) -> bool:
    """A fixed 15% of the examples is never used for training, so scores stay honest between runs."""
    return int(hashlib.md5(question.strip().lower().encode()).hexdigest(), 16) % 100 < 15


def load(store) -> tuple[list[dict], list[dict]]:
    rows = store.all("SELECT * FROM pairs WHERE approved=1 ORDER BY id")
    groups: dict[str, bool] = {}
    train, test = [], []
    for r in rows:  # questions about one passage stay on one side
        key = (r["passage"] or r["question"]).strip()
        groups.setdefault(key, held_out(key))
        (test if groups[key] else train).append(r)
    if len(test) < 5 and len(rows) >= 20:
        keys = list(dict.fromkeys((r["passage"] or r["question"]).strip() for r in rows))
        pick = set(keys[:: max(2, len(keys) // 5)])
        test = [r for r in rows if (r["passage"] or r["question"]).strip() in pick]
        train = [r for r in rows if (r["passage"] or r["question"]).strip() not in pick]
    return train, test


def messages(row: dict, others: list[dict], rng: random.Random, absent=False, limit=1536) -> list[dict]:
    """The same prompt that the app uses, so that the model practises the real task."""
    lang = LANGUAGE_NAMES.get(language(row["question"]), "the language of the question")
    picked = rng.sample(others, min(len(others), rng.randint(1, 3))) if others else []
    parts = [(p["context"], p["passage"]) for p in picked if p["passage"] and p["passage"] != row["passage"]]
    room = limit * 0.85 - 330 - tokens(row["question"] + row["answer"]) - (0 if absent else tokens((row["context"] or "") * 2 + (row["passage"] or "")))
    while parts and sum(tokens((c or "") * 2 + t) + 10 for c, t in parts) > room and len(parts) > absent:
        parts.pop()  # fewer other passages, so that the example fits
    if not absent:
        parts.append((row["context"] or "", row["passage"] or ""))
    rng.shuffle(parts)
    listing = "\n\n".join(f"[{i + 1}] {c.split(' > ')[0]} ({c})\n{t}" for i, (c, t) in enumerate(parts))
    answer = "NOT_FOUND"
    if not absent:
        n = next(i for i, p in enumerate(parts) if p[1] == (row["passage"] or "")) + 1
        answer = re.sub(r"\s*\[\d+\]", "", row["answer"]).strip() + f" [{n}]"
    return [{"role": "system", "content": SYSTEM.format(language=lang)},
            {"role": "user", "content": f"Sources:\n\n{listing}\n\nQuestion: {row['question']}"},
            {"role": "assistant", "content": answer}]


def export(store, fmt="jsonl") -> str:
    rows = store.all("SELECT question,answer,passage,context,origin,approved FROM pairs ORDER BY id")
    if fmt == "csv":
        f = io.StringIO()
        w = csv.DictWriter(f, ["question", "answer", "passage", "context", "origin", "approved"])
        w.writeheader()
        w.writerows(rows)
        return "\ufeff" + f.getvalue()
    return "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)


def import_text(store, text: str, name: str) -> tuple[int, int]:
    """Read JSONL, JSON or CSV with question and answer columns. The passage is optional."""
    text = text.lstrip("\ufeff")
    if name.lower().endswith(".csv"):
        rows = list(csv.DictReader(io.StringIO(text)))
    elif text.lstrip().startswith("["):
        rows = json.loads(text)
    else:
        rows = [json.loads(x) for x in text.splitlines() if x.strip()]
    ok = bad = 0
    for r in rows:
        low = {str(k).strip().lower(): v for k, v in r.items() if k} if isinstance(r, dict) else {}
        q = clean(str(low.get("question") or low.get("instruction") or low.get("prompt") or ""))
        a = clean(str(low.get("answer") or low.get("output") or low.get("response") or low.get("completion") or ""))
        if not q or not a:
            bad += 1
            continue
        p = clean(str(low.get("passage") or low.get("context_text") or low.get("input") or ""))
        store.run("INSERT INTO pairs(question,answer,passage,context,origin,approved,created) VALUES(?,?,?,?,?,1,?)",
                  (q, a, p, str(low.get("context") or ""), "imported", time.time()))
        ok += 1
    return ok, bad
