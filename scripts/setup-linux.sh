#!/bin/sh
# Sets up SuperRAG from source on Linux (needs internet). Then start it with: .venv/bin/python -m superrag
set -e
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
mkdir -p runtime/cpu
curl -L https://github.com/ggml-org/llama.cpp/releases/download/b12939/llama-b12939-bin-ubuntu-x64.tar.gz | tar xz -C runtime/cpu
echo "For NVIDIA cards, build llama.cpp with CUDA and put its files in runtime/cuda."
echo "Models: python3 scripts/make_package.py --parts models --out ."
