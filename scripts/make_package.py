"""Builds the complete offline folder for Windows from the official sources.

Run once on a computer with internet (Windows, Linux or macOS, any Python 3.9+ with pip):

    python scripts/make_package.py                             everything
    python scripts/make_package.py --parts app runtime models  without fine-tuning
    python scripts/make_package.py --check                     verify an existing folder

Inside the SuperRAG download, Download-Models.bat runs it to add the missing parts to that folder.

The finished folder works without internet and can be copied to other computers.
Downloads continue where they stopped, and every file is checked with SHA-256.
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
MANIFEST = json.loads((HERE / "manifest.json").read_text(encoding="utf-8"))
WIN = ["--platform", "win_amd64", "--python-version", "3.11", "--implementation", "cp",
       "--abi", "cp311", "--abi", "abi3", "--abi", "none", "--only-binary=:all:"]


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(1 << 22)
            if not b:
                return h.hexdigest()
            h.update(b)


def fetch(url, dest, sha=None):
    """Download with resume. Returns when the file is complete and correct."""
    dest = Path(dest)
    mark = dest.with_name(dest.name + ".ok")
    if dest.exists() and (mark.exists() or (sha and sha256(dest) == sha) or not sha):
        return dest
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    for attempt in range(8):
        have = part.stat().st_size if part.exists() else 0
        req = urllib.request.Request(url, headers={"User-Agent": "superrag-setup", **({"Range": f"bytes={have}-"} if have else {})})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                if have and r.status != 206:
                    have = 0
                total = have + int(r.headers.get("Content-Length") or 0)
                last = 0.0
                with open(part, "ab" if have else "wb") as f:
                    while True:
                        b = r.read(1 << 20)
                        if not b:
                            break
                        f.write(b)
                        have += len(b)
                        if time.time() - last > 1:
                            last = time.time()
                            print(f"\r  {dest.name}  {have / 1e6:,.0f} of {total / 1e6:,.0f} MB   ", end="", flush=True)
            if total and have < total:
                raise OSError("connection closed early")
            print(f"\r  {dest.name}  {have / 1e6:,.0f} MB            ")
        except urllib.error.HTTPError as e:
            if e.code == 416:  # nothing left to download
                pass
            elif e.code in (429, 500, 502, 503, 504) and attempt < 7:
                time.sleep(5 * (attempt + 1))
                continue
            else:
                raise SystemExit(f"\nDownload failed ({e.code}): {url}")
        except (OSError, urllib.error.URLError) as e:
            print(f"\n  Connection problem ({e}). Trying again.")
            time.sleep(3 * (attempt + 1))
            continue
        if sha and sha256(part) != sha:
            part.unlink()
            print("  The file was damaged on the way. Downloading it again.")
            continue
        part.replace(dest)
        return dest
    raise SystemExit(f"Download failed: {url}")


def pip(*args):
    r = subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", *map(str, args)])
    if r.returncode:
        raise SystemExit("pip reported a problem. See the text above.")


def wheels(req, folder, links):
    """Collect every package for Windows and Python 3.11 as installer files."""
    folder.mkdir(parents=True, exist_ok=True)
    pip("download", "-q", "-r", req, "-d", folder, "--find-links", links, *WIN)


def unzip(src, dest, strip=False):
    dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(src) as z:
        z.extractall(dest)


def build_app(out, cache):
    print("App files")
    for name in ("superrag", "scripts", "docs", "licenses"):
        shutil.copytree(REPO / name, out / name, dirs_exist_ok=True, ignore=shutil.ignore_patterns("__pycache__"))
    for name in ("llm", "embedding", "reranker", "ocr", "adapters", "finetune"):
        (out / "models" / name).mkdir(parents=True, exist_ok=True)
    for name in ("README.md", "requirements.txt", "requirements-finetune.txt", "THIRD_PARTY.md", "Start-Web.bat", "Start-Desktop.bat", "Download-Models.bat"):
        shutil.copy2(REPO / name, out / name)
    shutil.copy2(REPO / "desktop" / "bin" / "SuperRAG.exe", out / "SuperRAG.exe")
    for bat in [*out.glob("*.bat"), *(out / "scripts").glob("*.bat")]:  # Windows line ends, wherever this runs
        bat.write_bytes(bat.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))

    print("Python packages")
    w = out / "wheels"
    w.mkdir(parents=True, exist_ok=True)
    for spec in MANIFEST["source_only"]:  # published without an installer file, so it is built here
        name = spec.split(">")[0].split("=")[0]
        if not list(w.glob(name.replace("-", "_") + "*.whl")):
            pip("wheel", "-q", "--no-deps", "-w", w, spec)
    wheels(REPO / "requirements.txt", w, w)
    # pip leaves these out when this script runs on Linux or macOS
    pip("download", "-q", "--no-deps", "-d", w, *WIN, *MANIFEST["windows_only"])

    print("Python")
    m = MANIFEST["python"]
    tar = fetch(m["url"], cache / "python.tar.gz", m["sha256"])
    if not (out / "python" / "python.exe").exists():
        with tarfile.open(tar) as t:
            t.extractall(out, **({"filter": "data"} if hasattr(tarfile, "data_filter") else {}))
    site = out / "python" / "Lib" / "site-packages"
    if not (site / "fastapi").exists():
        pip("install", "-q", "--no-index", "--find-links", w, "--target", site, "--upgrade", *WIN, "-r", REPO / "requirements.txt", *MANIFEST["windows_only"])


def build_runtime(out, cache):
    print("Model runner")
    for kind, files in MANIFEST["runtime"].items():
        dest = out / "runtime" / kind
        if not (dest / "llama-server.exe").exists():
            for f in files:
                unzip(fetch(f["url"], cache / Path(f["url"]).name, f["sha256"]), dest)
    # Microsoft C++ runtime files go next to each program, so that nothing has to be installed.
    with zipfile.ZipFile(next((out / "wheels").glob("msvc_runtime-*.whl"))) as z:
        for i in z.namelist():
            if "/Scripts/" in i and i.endswith(".dll"):
                for dest in [out / "python", *(out / "runtime" / k for k in MANIFEST["runtime"])]:
                    p = dest / Path(i).name
                    if not p.exists():
                        p.write_bytes(z.read(i))
    conv = out / "runtime" / "convert"
    if not (conv / "convert_hf_to_gguf.py").exists():
        m = MANIFEST["converter"]
        src = fetch(m["url"], cache / "llama.cpp.tar.gz")
        conv.mkdir(parents=True, exist_ok=True)
        with tarfile.open(src) as t:
            for i in t.getmembers():
                rel = "/".join(i.name.split("/")[1:])
                if i.isfile() and (rel in m["files"] or rel.startswith(tuple(m["folders"]))) and ".." not in rel:
                    p = conv / rel
                    p.parent.mkdir(parents=True, exist_ok=True)
                    p.write_bytes(t.extractfile(i).read())


def build_models(out, items):
    for f in items:
        fetch(f["url"], out / "models" / f["path"], f.get("sha256"))
        if f.get("characters"):  # the OCR reader wants its character list as a text file
            text = (out / "models" / f["path"]).read_text(encoding="utf-8")
            (out / "models" / f["characters"]).write_text("\n".join(characters(text)), encoding="utf-8", newline="\n") \
                if sys.version_info >= (3, 10) else (out / "models" / f["characters"]).write_bytes("\n".join(characters(text)).encode())
            (out / "models" / f["path"]).unlink()


def characters(yml):
    """The character_dict list of a PaddleOCR file, without needing a YAML package."""
    out, on = [], False
    for ln in yml.split("\n"):
        if ln.strip() == "character_dict:":
            on = True
        elif on:
            s = ln.strip(" ")
            if not s.startswith("- ") and s != "-":
                break
            v = s[2:]
            if len(v) >= 2 and v[0] == v[-1] == "'":
                v = v[1:-1].replace("''", "'")
            elif len(v) >= 2 and v[0] == v[-1] == '"':
                v = json.loads(v)
            out.append(v)
    return out


def torch_file():
    return MANIFEST["torch"]["url"].split("/")[-1].replace("%2B", "+")


def check(out, parts):
    bad = 0
    for part in [p for p in ("models", "finetune") if p in parts]:
        for f in MANIFEST[part]:
            p = out / "models" / f["path"]
            if f.get("characters"):
                p = out / "models" / f["characters"]
            ok = p.exists() and (f.get("characters") or not f.get("sha256") or sha256(p) == f["sha256"])
            print(("ok       " if ok else "MISSING  " if not p.exists() else "DAMAGED  ") + str(p.relative_to(out)))
            bad += not ok
    for p in ("SuperRAG.exe", "python/python.exe", "runtime/cuda/llama-server.exe", "runtime/cpu/llama-server.exe",
              *(["runtime/convert/convert_hf_to_gguf.py", "wheels-finetune/" + torch_file()] if "finetune" in parts else [])):
        ok = (out / p).exists()
        print(("ok       " if ok else "MISSING  ") + p)
        bad += not ok
    return bad


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=REPO.parent / "SuperRAG-offline")
    ap.add_argument("--parts", nargs="+", choices=["app", "runtime", "models", "finetune"], default=["app", "runtime", "models", "finetune"])
    ap.add_argument("--check", action="store_true")
    a = ap.parse_args()
    out = a.out.resolve()
    if a.check:
        sys.exit(1 if check(out, a.parts) else 0)
    out.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(out).free / 1e9
    need = sum({"app": 1, "runtime": 3, "models": 9, "finetune": 17}[p] for p in a.parts)
    print(f"Building {out}\nAbout {need} GB of free space is needed at first use. {free:,.0f} GB is free.")
    cache = out / "downloads" if out == REPO else out.parent / "SuperRAG-downloads"
    cache.mkdir(parents=True, exist_ok=True)
    if "app" in a.parts:
        if out == REPO:
            raise SystemExit("Choose another folder with --out")
        build_app(out, cache)
    if "runtime" in a.parts:
        build_runtime(out, cache)
    if "models" in a.parts:
        print("Models")
        build_models(out, MANIFEST["models"])
    if "finetune" in a.parts:
        print("Fine-tuning packages and trainable models")
        w, torch = out / "wheels-finetune", MANIFEST["torch"]
        fetch(torch["url"], w / torch_file(), torch["sha256"])  # 2.6 GB: pip cannot continue a broken download
        wheels(HERE / "requirements-finetune-offline.txt", w, w)
        build_models(out, MANIFEST["finetune"])
    if out == REPO:
        shutil.rmtree(cache, ignore_errors=True)
    ready = (out / "runtime" / "cpu").exists() and any((out / "models" / "llm").glob("*.gguf"))
    print(f"\nDone: {out}\n" + ("This folder works without internet. Open SuperRAG.exe in it." if ready else "The models are still missing. Open Download-Models.bat in it, or add --parts runtime models."))


if __name__ == "__main__":
    main()
