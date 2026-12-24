"""Joins the .part files of the download and checks every large file."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent)


def main():
    known = json.loads((ROOT / "scripts" / "manifest.json").read_text(encoding="utf-8"))
    sha = {"models/" + f["path"]: f.get("sha256") for f in known["models"] + known["finetune"]}
    sha.update(known.get("wheels", {}))
    bad = 0
    for first in sorted(ROOT.rglob("*.part01")):
        target = first.with_suffix("")
        rel = target.relative_to(ROOT).as_posix()
        parts = sorted(first.parent.glob(target.name + ".part[0-9][0-9]"))
        print(f"Joining {rel} ({len(parts)} parts)", flush=True)
        h = hashlib.sha256()
        tmp = target.with_name(target.name + ".joining")
        with open(tmp, "wb") as out:
            for p in parts:
                with open(p, "rb") as f:
                    while True:
                        b = f.read(1 << 22)
                        if not b:
                            break
                        h.update(b)
                        out.write(b)
        if sha.get(rel) and h.hexdigest() != sha[rel]:
            tmp.unlink()
            bad += 1
            print("  This file is incomplete. Check that all zip files are downloaded completely, and run Unpack.bat again.")
            continue
        tmp.replace(target)
        for p in parts:
            p.unlink()
    missing = [p for p in ("python/python.exe", "runtime/cuda/llama-server.exe", "models/llm") if not (ROOT / p).exists()]
    if missing:
        print("Missing:", ", ".join(missing), "- unpack all SuperRAG-1 and SuperRAG-2 zip files.")
    if bad or missing:
        return 1
    print("Everything is in place.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
