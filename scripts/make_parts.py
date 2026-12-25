"""Packs a finished folder into numbered zip files, for places with a file size limit.

    python scripts/make_parts.py ../SuperRAG-offline ../parts          files of about 500 MB
    python scripts/make_parts.py ../SuperRAG-offline ../parts 1950     files of up to 1950 MB

A web address as the fourth value also writes Get-SuperRAG.bat, a small file that downloads
all parts from there and unpacks them.

Files that do not fit into one zip are cut into .part files. Unpack.bat, which this script
writes next to the zip files, unpacks everything and joins them again.
"""
import hashlib
import json
import sys
import zipfile
import zlib
from pathlib import Path

LIMIT = int(sys.argv[3] if len(sys.argv) > 3 else 515) * 1_000_000
STORED = (".gguf", ".whl", ".onnx", ".safetensors")
BLOCK = 1 << 22

UNPACK = r"""@echo off
rem Put this file next to all SuperRAG-part files and open it. No internet needed.
title Unpacking SuperRAG
cd /d "%~dp0"
set "BAD="
for %%n in (@NUMBERS@) do (
  if not exist "SuperRAG-part-%%n.zip" (
    echo Missing: SuperRAG-part-%%n.zip
    set "BAD=1"
  )
)
if defined BAD (echo Download the missing files into this folder, and open Unpack.bat again. & pause & exit /b 1)
for %%n in (@NUMBERS@) do (
  echo Unpacking part %%n of @COUNT@
  "%SystemRoot%\System32\tar.exe" -xf "SuperRAG-part-%%n.zip"
  if errorlevel 1 (echo SuperRAG-part-%%n.zip is damaged. Download it again. & pause & exit /b 1)
)
SuperRAG\python\python.exe SuperRAG\scripts\join_parts.py
if errorlevel 1 (pause & exit /b 1)
echo Done. Open SuperRAG.exe in the SuperRAG folder. You can delete the zip files now.
pause
"""


GET = r"""@echo off
rem Downloads all parts of SuperRAG, then unpacks and checks them. Open it again to continue after a break.
title Downloading SuperRAG
cd /d "%~dp0"
if not exist SuperRAG-download mkdir SuperRAG-download
cd SuperRAG-download
echo This downloads about @GB@ GB into %CD%
echo Keep about 25 GB free on this drive.
for %%f in (@FILES@) do call :get %%f
for %%f in (@FILES@) do (
  if not exist "%%f" goto broken
)
call Unpack.bat
exit /b

:get
if exist "%1" exit /b 0
set TRY=0
:again
echo.
echo Downloading %1
curl.exe -L --fail -C - -o "%1.tmp" "@URL@/%1"
if not errorlevel 1 goto complete
set /a TRY+=1
if %TRY% GEQ 20 exit /b 1
echo Connection lost. Continuing in 5 seconds.
ping -n 6 127.0.0.1 >nul
goto again
:complete
ren "%1.tmp" "%1"
exit /b 0

:broken
echo.
echo The download is not complete. Open this file again to continue where it stopped.
pause
exit /b 1
"""


def packed_size(f):
    if f.suffix in STORED:
        return f.stat().st_size
    c, n = zlib.compressobj(6, zlib.DEFLATED, -15), 0
    with open(f, "rb") as h:
        while b := h.read(BLOCK):
            n += len(c.compress(b))
    return n + len(c.flush())


class Parts:
    def __init__(self, out):
        self.out, self.n, self.z = out, 0, None
        self.next()

    def next(self):
        if self.z:
            self.z.close()
        self.n += 1
        self.z = zipfile.ZipFile(self.out / f"SuperRAG-part-{self.n:02d}.zip", "w", compresslevel=6)

    def room(self):
        used = self.z.fp.tell() + sum(2 * len(i.filename) + 200 for i in self.z.infolist())
        return LIMIT - used - 1000

    def add(self, f, name, start, size):
        info = zipfile.ZipInfo("SuperRAG/" + name, date_time=(2026, 1, 1, 0, 0, 0))
        info.compress_type = zipfile.ZIP_STORED if f.suffix in STORED or start or size < f.stat().st_size else zipfile.ZIP_DEFLATED
        info.external_attr = 0o644 << 16
        info.file_size = size
        with open(f, "rb") as src, self.z.open(info, "w") as dst:
            src.seek(start)
            while size:
                b = src.read(min(BLOCK, size))
                dst.write(b)
                size -= len(b)


def main():
    folder, out = Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    files = sorted(p for p in folder.rglob("*") if p.is_file() and "__pycache__" not in p.parts and p.suffix not in (".ok", ".part"))
    sizes = {f: packed_size(f) for f in files}
    parts, joined = Parts(out), {}
    for f in [f for f in files if sizes[f] < LIMIT - 1_000_000]:
        if sizes[f] + 1000 > parts.room():
            parts.next()
        parts.add(f, f.relative_to(folder).as_posix(), 0, f.stat().st_size)
    for f in [f for f in files if sizes[f] >= LIMIT - 1_000_000]:
        rel, size, start, k = f.relative_to(folder).as_posix(), f.stat().st_size, 0, 0
        while start < size:
            if parts.room() < 20_000_000:
                parts.next()
            step, k = min(size - start, parts.room()), k + 1
            parts.add(f, f"{rel}.part{k:02d}", start, step)
            start += step
        with open(f, "rb") as h:
            joined[rel] = {"parts": k, "sha256": hashlib.file_digest(h, "sha256").hexdigest()}
    parts.z.writestr("SuperRAG/parts.json", json.dumps(joined, indent=1))
    parts.z.close()
    numbers = " ".join(f"{i:02d}" for i in range(1, parts.n + 1))
    bat = UNPACK.replace("@NUMBERS@", numbers).replace("@COUNT@", str(parts.n))
    (out / "Unpack.bat").write_bytes(bat.replace("\n", "\r\n").encode())
    if len(sys.argv) > 4:
        names = " ".join(["Unpack.bat"] + [f"SuperRAG-part-{i:02d}.zip" for i in range(1, parts.n + 1)])
        gb = round(sum(p.stat().st_size for p in out.glob("SuperRAG-part-*.zip")) / 1e9)
        get = GET.replace("@FILES@", names).replace("@URL@", sys.argv[4].rstrip("/")).replace("@GB@", str(gb))
        (out / "Get-SuperRAG.bat").write_bytes(get.replace("\n", "\r\n").encode())
    print(f"{parts.n} files in {out}")


if __name__ == "__main__":
    main()
