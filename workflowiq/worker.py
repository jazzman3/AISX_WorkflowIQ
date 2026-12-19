import logging, signal, threading
from .config import Settings
from .db import DB
from .engine import Engine
def main():
    logging.basicConfig(level=logging.INFO,format="%(asctime)s %(levelname)s %(message)s")
    s=Settings.from_env();db=DB(s.db);db.init();stop=threading.Event()
    for sig in (signal.SIGTERM,signal.SIGINT):signal.signal(sig,lambda *_:stop.set())
    Engine(db,s).run(stop)
if __name__=="__main__":main()
