"""Central project paths so the backend works from any current directory."""

import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
PROJECT_ROOT = Path(os.getenv("KYC_PROJECT_ROOT", str(BACKEND_DIR.parent)))
FRONTEND_DIR = Path(os.getenv("KYC_FRONTEND_DIR", str(PROJECT_ROOT / "frontend")))
DATA_DIR = Path(os.getenv("KYC_DATA_DIR", str(PROJECT_ROOT / "data")))
