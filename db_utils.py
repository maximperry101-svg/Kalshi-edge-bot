"""One persistent path prefix, one connection per owning thread."""
import os
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path


def database():
    directory = os.getenv("DB_DIR")
    if not directory and os.getenv("DB_PATH"):
        return os.environ["DB_PATH"]  # preserve mounted legacy ledgers
    root = Path(directory or os.getenv("RAILWAY_VOLUME_MOUNT_PATH") or
                ("/data" if os.getenv("RAILWAY_PROJECT_ID") else "."))
    return str(root / "bot.db")


def connect(path):
    if str(path) != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    try:
        db.execute("PRAGMA busy_timeout=5000")
        mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
        if mode != "wal" and str(path) != ":memory:":
            raise RuntimeError("WAL unavailable")
        db.execute("PRAGMA synchronous=NORMAL")
        return db
    except BaseException:
        db.close()
        raise


@contextmanager
def get_db_connection(path):
    with closing(connect(path)) as db, db:
        yield db
