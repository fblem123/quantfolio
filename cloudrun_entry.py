"""Cloud Run entrypoint for QuantFolio full-stack FastAPI + SPA service."""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENDOR = ROOT / "vendor"
BACKEND = ROOT / "backend"
for path in (str(VENDOR), str(BACKEND), str(ROOT)):
    if path not in sys.path:
        sys.path.insert(0, path)

try:
    import sqlite3  # noqa: F401
except ImportError:
    import pysqlite3
    import pysqlite3.dbapi2

    sys.modules["sqlite3"] = pysqlite3
    sys.modules["sqlite3.dbapi2"] = pysqlite3.dbapi2

os.environ.setdefault("FIREBASE_AUTH_MODE", "true")
os.environ.setdefault("SERVE_FRONTEND", "true")

import uvicorn  # noqa: E402


def main():
    port = int(os.environ.get("PORT", "8080"))
    uvicorn.run("main:app", host="0.0.0.0", port=port, access_log=False)


if __name__ == "__main__":
    main()
