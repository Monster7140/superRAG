"""Finds the passages that answer a question: meaning + keywords, then a careful re-read."""
from __future__ import annotations

from . import config
from .text import language


def signature(plan: dict) -> str:
    """Vectors made by different search models cannot be mixed. This tells them apart."""
    return plan.get("embedding") or "none"


def search(store, models, plan, questions: list[str], docs: set[int], keywords: str = "", with_rerank=True) -> list[dict]:
    """questions[0] is the user's question; the others are the same question in other languages."""
    if not docs:
        return []
    dk, kk = config.get("search.dense_k"), config.get("search.keyword_k")
    sig = signature(plan)
    fused: dict[int, float] = {}
    if any(q.strip() for q in questions):
        vecs = models.embed(questions, query=True)
        for v in vecs:
            for r, (i, _) in enumerate(store.dense(v, dk, docs, sig)):
                fused[i] = fused.get(i, 0) + 1 / (60 + r)
    for q in questions + ([keywords] if keywords.strip() else []):
        for r, (i, _) in enumerate(store.keyword(q, kk, docs)):
            fused[i] = fused.get(i, 0) + 1 / (60 + r)
    order = sorted(fused, key=lambda i: -fused[i])[: config.get("search.rerank_k")]
    found = store.chunks(order)
    hits = [dict(found[i], fused=fused[i]) for i in order if i in found]
    if not hits:
        return []
    if with_rerank and plan.get("reranker"):
        by_lang = {language(q): q for q in reversed(questions)}
        groups: dict[str, list[dict]] = {}
        for h in hits:  # compare each passage with the question in the passage's own language
            groups.setdefault(by_lang.get(h["lang"], questions[0]), []).append(h)
        for q, hs in groups.items():
            scores = models.rerank(q, [(h["context"] + "\n" + h["text"])[:3800] for h in hs])
            for h, s in zip(hs, scores):
                h["score"] = s
        hits.sort(key=lambda h: (-h["score"], -h["fused"]))
    else:
        for h in hits:
            h["score"] = 1.0
    return hits


def with_neighbors(store, hit: dict, n: int) -> str:
    """The passage plus the text around it, without repeating the overlap."""
    if n <= 0 or hit["kind"] == "table":
        return hit["text"]
    out = ""
    for c in store.neighbors(hit["doc_id"], hit["seq"], n):
        if c["kind"] == "table":
            continue
        t = c["text"]
        for k in range(min(len(out), len(t), 600), 15, -1):
            if out.endswith(t[:k]):
                t = t[k:]
                break
        out += ("\n" if out and t and not t.startswith("\n") else "") + t
    return out or hit["text"]
