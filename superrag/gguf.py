"""Reads the header of a GGUF model file (metadata only, never the weights)."""
import struct
from functools import lru_cache
from pathlib import Path

_FMT = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


class NotGGUF(ValueError):
    pass


def _read(f, n):
    b = f.read(n)
    if len(b) != n:
        raise NotGGUF("The file is incomplete")
    return b


def _string(f):
    return _read(f, struct.unpack("<Q", _read(f, 8))[0]).decode("utf-8", "replace")


def _value(f, t):
    if t == 8:
        return _string(f)
    if t == 9:
        et, n = struct.unpack("<IQ", _read(f, 12))
        if et == 8:
            for _ in range(n):
                f.seek(struct.unpack("<Q", _read(f, 8))[0], 1)
            return None
        if et not in _FMT:
            raise NotGGUF("Unknown array type")
        size = struct.calcsize(_FMT[et])
        if n > 4096:
            f.seek(size * n, 1)
            return None
        return [struct.unpack(_FMT[et], _read(f, size))[0] for _ in range(n)]
    if t not in _FMT:
        raise NotGGUF("Unknown value type")
    return struct.unpack(_FMT[t], _read(f, struct.calcsize(_FMT[t])))[0]


@lru_cache(maxsize=256)
def _meta(path: str, mtime: float, size: int) -> dict:
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise NotGGUF("Not a GGUF model file")
        _version, _tensors, count = struct.unpack("<IQQ", _read(f, 20))
        meta = {}
        for _ in range(count):
            key = _string(f)
            meta[key] = _value(f, struct.unpack("<I", _read(f, 4))[0])
        return meta


def metadata(path) -> dict:
    st = Path(path).stat()
    return _meta(str(path), st.st_mtime, st.st_size)


def info(path) -> dict:
    """The few facts the app needs, plus an estimate of context memory per token."""
    m = metadata(path)
    arch = m.get("general.architecture", "")
    g = lambda k, d=None: m.get(f"{arch}.{k}", d)
    layers = g("block_count", 0) or 0
    heads = g("attention.head_count", 1)
    kv = g("attention.head_count_kv", heads)
    embd = g("embedding_length", 0) or 0
    head0 = max(heads) if isinstance(heads, list) else heads or 1
    key_len = g("attention.key_length") or (embd // max(head0, 1))
    val_len = g("attention.value_length") or key_len
    kv_sum = sum(kv) if isinstance(kv, list) else (kv or 0) * layers
    interval = g("full_attention_interval")
    if interval and not isinstance(kv, list):  # hybrid models keep a cache in every Nth layer only
        kv_sum = (kv or 0) * (layers // interval)
    return {
        "name": m.get("general.name") or Path(path).stem, "arch": arch, "layers": layers,
        "context": g("context_length", 0) or 0, "dim": embd, "pooling": g("pooling_type"),
        "kv_bytes_per_token": kv_sum * (key_len + val_len) * 2,  # 16-bit cache
        "size_mb": round(Path(path).stat().st_size / 2**20),
    }
