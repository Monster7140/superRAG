#!/bin/sh
# Builds desktop/bin/SuperRAG.exe on Linux with Qt 5.7.1 and MinGW, as one file without DLLs.
# Needs: g++-mingw-w64-i686-posix, perl, make, g++, curl. Takes about 15 minutes the first time.
set -e
ROOT=$(cd "$(dirname "$0")/.." && pwd)
WORK=${QT_WORK:-$HOME/qt571}
if [ ! -x "$WORK/qt/bin/qmake" ]; then
  mkdir -p "$WORK" && cd "$WORK"
  curl -L https://codeload.github.com/qt/qtbase/tar.gz/refs/tags/v5.7.1 | tar xz
  cd qtbase-5.7.1
  mkdir -p .git   # tells configure to create the header folders
  patch -p1 < "$ROOT/desktop/qt-5.7.1-new-mingw.patch"
  ./configure -opensource -confirm-license -release -static -prefix "$WORK/qt" -xplatform win32-g++ \
    -device-option CROSS_COMPILE=i686-w64-mingw32- -no-opengl -no-openssl -no-dbus -no-icu -qt-zlib -qt-libpng -qt-libjpeg \
    -qt-freetype -qt-pcre -no-sql-sqlite -nomake examples -nomake tests -no-compile-examples -no-pch -no-iconv
  make -j"$(nproc)" && make install
fi
mkdir -p "$WORK/app" && cd "$WORK/app"
"$WORK/qt/bin/qmake" "$ROOT/desktop/SuperRAG.pro"
make -j"$(nproc)"
mkdir -p "$ROOT/desktop/bin" && cp release/SuperRAG.exe "$ROOT/desktop/bin/"
echo "Built $ROOT/desktop/bin/SuperRAG.exe"
