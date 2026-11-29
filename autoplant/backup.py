"""Backup and restore of the team server's data directory (SQLite database + project folders).

    autoplant-backup backup  <data_dir> <backup.zip> [--keep N]   consistent snapshot (SQLite online backup API, safe while the server runs)
    autoplant-backup restore <backup.zip> <empty_data_dir>
With --keep N the oldest `<name>-*.zip` files next to the target are deleted so that N remain. Run it from cron / a scheduled task and copy the zip off the machine."""
from __future__ import annotations
import argparse, os, shutil, sqlite3, sys, tempfile, time, zipfile


def backup(data_dir: str, dest_zip: str, keep: int = 0) -> str:
    db = os.path.join(data_dir, "autoplant.db")
    if not os.path.isfile(db):
        raise FileNotFoundError(f"no autoplant.db in {data_dir}")
    with tempfile.TemporaryDirectory() as tmp:
        snap = os.path.join(tmp, "autoplant.db")
        src, dst = sqlite3.connect(db, timeout=30), sqlite3.connect(snap)
        try:
            src.backup(dst)
        finally:
            dst.close()
            src.close()
        os.makedirs(os.path.dirname(os.path.abspath(dest_zip)), exist_ok=True)
        with zipfile.ZipFile(dest_zip, "w", zipfile.ZIP_DEFLATED) as z:
            z.write(snap, "autoplant.db")
            proj = os.path.join(data_dir, "projects")
            for root, _, files in os.walk(proj):
                for f in files:
                    full = os.path.join(root, f)
                    z.write(full, os.path.relpath(full, data_dir))
    if keep > 0:
        stem = os.path.basename(dest_zip).rsplit("-", 1)[0]
        folder = os.path.dirname(os.path.abspath(dest_zip))
        old = sorted(f for f in os.listdir(folder) if f.startswith(stem + "-") and f.endswith(".zip"))
        for f in old[:-keep]:
            os.remove(os.path.join(folder, f))
    return dest_zip


def restore(zip_path: str, data_dir: str):
    if os.path.isdir(data_dir) and os.listdir(data_dir):
        raise FileExistsError(f"{data_dir} is not empty - restore into a new directory")
    os.makedirs(data_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as z:
        bad = [n for n in z.namelist() if n.startswith("/") or ".." in n.split("/")]
        if bad:
            raise ValueError(f"unsafe path in backup: {bad[0]}")
        z.extractall(data_dir)
    con = sqlite3.connect(os.path.join(data_dir, "autoplant.db"))
    try:
        ok = con.execute("pragma integrity_check").fetchone()[0]
    finally:
        con.close()
    if ok != "ok":
        raise ValueError(f"restored database failed the integrity check: {ok}")


def main(argv=None):
    ap = argparse.ArgumentParser("autoplant-backup")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backup")
    b.add_argument("data_dir")
    b.add_argument("dest")
    b.add_argument("--keep", type=int, default=0)
    r = sub.add_parser("restore")
    r.add_argument("zip")
    r.add_argument("data_dir")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "backup":
            print(backup(a.data_dir, a.dest.replace("{date}", time.strftime("%Y%m%d-%H%M%S")), a.keep))
        else:
            restore(a.zip, a.data_dir)
            print(f"restored into {a.data_dir}")
    except (OSError, ValueError, sqlite3.Error) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
