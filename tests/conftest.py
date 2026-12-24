"""Tests run without any model: a small stand-in gives repeatable vectors, scores and answers."""
import os
import struct
import sys
import tempfile
import zlib
from pathlib import Path

HOME = Path(tempfile.mkdtemp(prefix="superrag-test-"))
os.environ.update(SUPERRAG_DATA=str(HOME / "data"), SUPERRAG_MODELS=str(HOME / "models"), SUPERRAG_RUNTIME=str(HOME / "runtime"))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import numpy as np  # noqa: E402
import pytest  # noqa: E402

from superrag import llama, paths  # noqa: E402
from superrag.text import search_terms  # noqa: E402

MB = 2**20


def make_gguf(path: Path, arch="qwen35", layers=32, size_mb=1, **extra):
    """A file with a real GGUF header and empty content of the wanted size."""
    def s(x):
        b = x.encode()
        return struct.pack("<Q", len(b)) + b
    kv = {f"{arch}.block_count": layers, f"{arch}.attention.head_count": 16, f"{arch}.attention.head_count_kv": 4, f"{arch}.embedding_length": 4096,
          f"{arch}.context_length": 262144, f"{arch}.attention.key_length": 256, f"{arch}.attention.value_length": 256, f"{arch}.full_attention_interval": 4, **extra}
    out = b"GGUF" + struct.pack("<IQQ", 3, 0, len(kv) + 2)
    out += s("general.architecture") + struct.pack("<I", 8) + s(arch) + s("general.name") + struct.pack("<I", 8) + s(path.stem)
    for k, v in kv.items():
        out += s(k) + struct.pack("<II", 4, v)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.write(out)
        f.truncate(size_mb * MB)  # sparse: takes no space


def fake_vector(text):
    v = np.full(256, 1e-3, dtype=np.float32)
    for t in search_terms(text, query=True):
        v[zlib.crc32(t.encode()) % 256] += 1
    return v / np.linalg.norm(v)


@pytest.fixture(scope="session")
def client():
    paths.ensure()
    make_gguf(paths.MODELS / "llm" / "small.gguf", size_mb=500)
    make_gguf(paths.MODELS / "embedding" / "Qwen3-Embedding-test.gguf", arch="qwen3", size_mb=50)
    make_gguf(paths.MODELS / "reranker" / "rerank.gguf", arch="qwen3", size_mb=50)
    (paths.RUNTIME / "cpu").mkdir(parents=True, exist_ok=True)
    (paths.RUNTIME / "cpu" / "llama-server").touch()
    M = llama.Models
    M.reply = "NOT_FOUND"
    M.sql = ""
    M.embed = lambda self, texts, query=False: np.stack([fake_vector(t) for t in texts])

    def rerank(self, q, docs):
        want = set(search_terms(q, query=True))
        return [len(want & set(search_terms(d))) / max(1, len(want)) for d in docs]

    def chat_json(self, messages, schema, **kw):
        if "sql" in schema["properties"]:
            return {"sql": M.sql}
        q = messages[-1]["content"].split("Last question: ")[-1]
        return {"question": q, "translations": [], "keywords": [], "calculate": bool(M.sql)}

    def stream(self, messages, stop_event=None, **kw):
        M.seen = messages
        for i in range(0, len(M.reply), 5):
            yield "text", M.reply[i:i + 5]

    M.rerank, M.chat_json, M.stream = rerank, chat_json, stream
    from fastapi.testclient import TestClient

    from superrag import server
    with TestClient(server.create()) as c:
        yield c
