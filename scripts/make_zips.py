"""Packs the offline folder into zip files that stay under 2 GB each.

    python scripts/make_zips.py ../SuperRAG-offline ../zips

Files that are too big for one zip are cut into .part files. Unpack.bat joins them again.
"""
import sys
import zipfile
from pathlib import Path

LIMIT = 1_900_000_000
GROUPS = [("1-app", lambda p: not p.startswith(("models/", "wheels-finetune/"))),
          ("2-models", lambda p: p.startswith("models/") and not p.startswith("models/finetune/") and "-4B-" not in p),
          ("3-finetune", lambda p: True)]
STORED = (".gguf", ".safetensors", ".whl", ".onnx", ".zip")


def pieces(folder):
    """(group, path inside the folder, start, length) for every file, big files cut."""
    done = set()
    files = sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts and not p.name.endswith((".ok", ".part")))
    for name, want in GROUPS:
        for f in files:
            rel = f.relative_to(folder).as_posix()
            if rel in done or not want(rel):
                continue
            done.add(rel)
            size = f.stat().st_size
            if size <= LIMIT:
                yield name, rel, rel, 0, size
            else:
                for n, start in enumerate(range(0, size, LIMIT)):
                    yield name, rel, f"{rel}.part{n + 1:02d}", start, min(LIMIT, size - start)


def plan(folder):
    zips = {}
    for group, rel, inside, start, size in pieces(folder):
        bins = zips.setdefault(group, [])
        room = next((b for b in bins if sum(x[3] for x in b) + size <= LIMIT + 50_000_000), None)
        if room is None:
            bins.append(room := [])
        room.append((rel, inside, start, size))
    for group, bins in zips.items():
        for i, items in enumerate(bins):
            yield f"SuperRAG-{group}{'-' + str(i + 1) if len(bins) > 1 else ''}.zip", items


def write(folder, dest, items):
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
        for rel, inside, start, size in items:
            info = zipfile.ZipInfo("SuperRAG/" + inside, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_STORED if rel.endswith(STORED) else zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            info.file_size = size
            with open(folder / rel, "rb") as f, z.open(info, "w") as out:
                f.seek(start)
                while size > 0:
                    b = f.read(min(1 << 22, size))
                    out.write(b)
                    size -= len(b)


if __name__ == "__main__":
    src, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    only = sys.argv[3:]
    out.mkdir(parents=True, exist_ok=True)
    for name, items in plan(src):
        if only == ["--list"]:
            print(f"{name}  {sum(x[3] for x in items) / 1e9:.2f} GB  {len(items)} files")
        elif not only or name in only:
            write(src, out / name, items)
            print(f"{name}  {(out / name).stat().st_size / 1e9:.2f} GB", flush=True)
