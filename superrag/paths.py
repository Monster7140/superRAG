"""Every folder the app uses. All of them live beside the program, so the whole tree can be moved."""
import os
from pathlib import Path

ROOT = Path(os.environ.get("SUPERRAG_HOME") or Path(__file__).resolve().parent.parent)
DATA = Path(os.environ.get("SUPERRAG_DATA") or ROOT / "data")
MODELS = Path(os.environ.get("SUPERRAG_MODELS") or ROOT / "models")
RUNTIME = Path(os.environ.get("SUPERRAG_RUNTIME") or ROOT / "runtime")
WEB = Path(__file__).resolve().parent / "web"
FILES = DATA / "files"
LOGS = DATA / "logs"
JOBS = DATA / "finetune"
DB = DATA / "superrag.db"
TABLES_DB = DATA / "tables.db"
SETTINGS = DATA / "settings.yaml"

MODEL_KINDS = ("llm", "embedding", "reranker", "ocr", "adapters", "finetune")


def ensure():
    for d in (DATA, FILES, LOGS, JOBS, RUNTIME, *(MODELS / k for k in MODEL_KINDS)):
        d.mkdir(parents=True, exist_ok=True)
