"""Joins the .part files of a download and checks the result. Unpack.bat runs it."""
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def join(rel, count, sha):
    target = ROOT / rel
    parts = [target.with_name(f"{target.name}.part{k:02d}") for k in range(1, count + 1)]
    if target.exists() and not any(p.exists() for p in parts):
        return True  # joined before
    if not all(p.exists() for p in parts):
        print(f"Pieces of {rel} are missing. Open Unpack.bat again.")
        return False
    print(f"Joining {rel}", flush=True)
    digest, tmp = hashlib.sha256(), target.with_name(target.name + ".joining")
    with open(tmp, "wb") as out:
        for p in parts:
            with open(p, "rb") as f:
                while b := f.read(1 << 22):
                    digest.update(b)
                    out.write(b)
    if digest.hexdigest() != sha:
        tmp.unlink()
        print(f"{rel} is damaged. Download the SuperRAG-part files again.")
        return False
    tmp.replace(target)
    for p in parts:
        p.unlink()
    return True


def main():
    listing = ROOT / "parts.json"
    if not listing.exists():
        print("Nothing to join.")
        return 0
    items = json.loads(listing.read_text(encoding="utf-8")).items()
    if not all([join(rel, i["parts"], i["sha256"]) for rel, i in items]):
        return 1
    listing.unlink()
    print("All files are complete.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
