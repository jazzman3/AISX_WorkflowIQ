"""Consistent online SQLite backup; run with database filesystem access."""
import argparse, sqlite3, pathlib, os
def main():
    p=argparse.ArgumentParser();p.add_argument("source");p.add_argument("destination");a=p.parse_args()
    src=pathlib.Path(a.source);dst=pathlib.Path(a.destination)
    if not src.is_file() or dst.exists() or src.resolve()==dst.resolve():raise SystemExit("Source missing or destination already exists")
    fd=os.open(dst,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600);os.close(fd)
    try:
        with sqlite3.connect(src) as s,sqlite3.connect(dst) as d:
            s.backup(d)
            if d.execute("PRAGMA integrity_check").fetchone()[0]!="ok":raise RuntimeError("Backup integrity check failed")
        print("Backup completed; copy to encrypted, access-controlled storage.")
    except Exception:
        dst.unlink(missing_ok=True);raise
if __name__=="__main__":main()
