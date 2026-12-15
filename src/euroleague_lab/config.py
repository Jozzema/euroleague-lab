import os
from pathlib import Path

from dotenv import load_dotenv

REPO = Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    """The raw archive and warehouse location, from EL_DATA_DIR (env or .env). Kept outside the repo."""
    load_dotenv(REPO / ".env")
    value = os.environ.get("EL_DATA_DIR")
    if not value:
        raise SystemExit("EL_DATA_DIR is not set (see .env.example)")
    return Path(value).expanduser()
