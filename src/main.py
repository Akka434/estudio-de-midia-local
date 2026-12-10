"""Ponto de entrada do Estúdio de Mídia Local."""

from __future__ import annotations

import sys
from pathlib import Path

# Permite executar tanto via `python -m src.main` quanto `python src/main.py`
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.app import run_app  # noqa: E402


if __name__ == "__main__":
    run_app()
