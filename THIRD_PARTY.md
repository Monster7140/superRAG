# Third-party parts

The offline package contains these parts. Each one keeps its own licence.

| Part | Use | Licence |
| --- | --- | --- |
| Qt 5.7.1 (qtbase) | Desktop app, statically linked | LGPL 3 |
| llama.cpp | Runs the models, converts tuned models | MIT |
| NVIDIA CUDA runtime files | Graphics card support | NVIDIA CUDA EULA |
| Microsoft Visual C++ runtime files | Needed by the programs above | Microsoft Visual Studio licence, redistributable files |
| Python 3.11 (python-build-standalone) | Runs the app | PSF licence |
| Qwen3.5, Qwen3-Embedding, Qwen3-Reranker | Answer, search and ranking models | Apache 2.0 |
| PaddleOCR models | Text recognition | Apache 2.0 |
| PyTorch, transformers, peft | Fine-tuning | BSD 3, Apache 2.0 |
| Python packages in `wheels` | See `requirements.txt` | The licence is inside each package |

**Qt:** the source is at https://github.com/qt/qtbase/tree/v5.7.1, with the changes in `desktop/qt-5.7.1-new-mingw.patch`. The full source of the desktop app is in `desktop/`, so you can build it with another version of Qt. `scripts/build-desktop-linux.sh` shows every step.

The licence texts are in `licenses/`, in `python/LICENSE.txt`, in `runtime/*/LICENSE-*` and inside each Python package.

**NVIDIA files** (`cudart64_12.dll`, `cublas64_12.dll`, `cublasLt64_12.dll`) stay under the CUDA EULA: https://docs.nvidia.com/cuda/eula/index.html. They are only for use by this application on systems with NVIDIA graphics cards.

**Microsoft files** (`msvcp140*.dll`, `vcruntime140*.dll` and related) are unmodified and stay under the Microsoft Visual Studio licence terms.
