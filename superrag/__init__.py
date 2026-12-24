"""SuperRAG: a fully offline question-answering system for your own documents."""
__version__ = "1.0.0"


def _load_cpp_runtime():
    """Virtual environments keep the C++ runtime files where Windows does not look for them."""
    import ctypes
    import sys
    from pathlib import Path
    if sys.platform == "win32" and sys.prefix != sys.base_prefix:
        for name in ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll", "msvcp140_1.dll"):
            f = Path(sys.prefix) / "Scripts" / name
            if f.exists():
                try:
                    ctypes.WinDLL(str(f))
                except OSError:
                    pass


_load_cpp_runtime()
