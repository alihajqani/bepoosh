"""Consistent copy of the live SQLite database, checked, keeping the newest KEEP copies."""
import sqlite3
import sys
import time
from pathlib import Path

KEEP = 14


def backup(source: str, folder: str) -> Path:
    out = Path(folder) / f"bepoosh-{time.strftime('%Y%m%d-%H%M%S')}.sqlite3"
    part = out.with_suffix(".part")
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    dst = sqlite3.connect(part)
    try:
        src.backup(dst)
        if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise RuntimeError("backup failed the integrity check")
    finally:
        src.close()
        dst.close()
    part.chmod(0o600)
    part.rename(out)
    for old in sorted(Path(folder).glob("bepoosh-*.sqlite3"))[:-KEEP]:
        old.unlink()
    return out


if __name__ == "__main__":
    print("saved", backup(sys.argv[1], sys.argv[2]))
