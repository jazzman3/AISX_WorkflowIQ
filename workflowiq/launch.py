"""Load local .env and invoke API, worker or seed on Linux, macOS or Windows."""
import os, sys
from pathlib import Path
def load_env():
    path=Path(".env")
    if not path.exists(): raise SystemExit("Create .env first: python -m workflowiq.demo credentials")
    for line in path.read_text().splitlines():
        line=line.strip()
        if not line or line.startswith("#"): continue
        key, sep, value=line.partition("=")
        if not sep: raise SystemExit("Invalid .env line")
        if len(value)>=2 and value[0]==value[-1] and value[0] in {"'",'"'}:value=value[1:-1]
        os.environ.setdefault(key,value)
def main():
    if len(sys.argv)!=2 or sys.argv[1] not in {"api","worker","seed"}:raise SystemExit("Usage: python -m workflowiq.launch api|worker|seed")
    command=sys.argv[1];load_env()
    if command=="api":
        import uvicorn
        uvicorn.run("workflowiq.app:create_app",factory=True,host="127.0.0.1",port=8000,access_log=False)
    elif command=="worker":
        from .worker import main;main()
    else:
        from .demo import main;sys.argv=[sys.argv[0],"seed"];main()
if __name__=="__main__":main()
