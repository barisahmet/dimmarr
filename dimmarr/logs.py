"""Logging: an in-memory ring for the Logs page + daily rotating files in <config>/logs."""
import collections, logging, logging.handlers, os, threading, time

LEVELS = {"debug": logging.DEBUG, "info": logging.INFO, "warning": logging.WARNING, "error": logging.ERROR}
NAMES = {logging.DEBUG: "debug", logging.INFO: "info", logging.WARNING: "warning", logging.ERROR: "error",
         logging.CRITICAL: "error"}

class Ring(logging.Handler):
    def __init__(self, size=5000):
        super().__init__()
        self.buf = collections.deque(maxlen=size)
        self.seq = 0
        self.lk = threading.Lock()

    def emit(self, record):
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + logging.Formatter().formatException(record.exc_info)
            comp = record.name.split(".", 1)[1] if "." in record.name else "app"
            with self.lk:
                self.seq += 1
                self.buf.append({"id": self.seq, "ts": record.created, "level": NAMES.get(record.levelno, "info"),
                                 "component": comp.title(), "message": msg})
        except Exception:
            self.handleError(record)

    def query(self, min_level="info", component=None, search=None, after=0, limit=500):
        lv = LEVELS.get(min_level, logging.INFO)
        with self.lk:
            rows = list(self.buf)
        out = []
        for r in reversed(rows):
            if r["id"] <= after:
                break
            if LEVELS[r["level"]] < lv:
                continue
            if component and r["component"].lower() != component.lower():
                continue
            if search and search.lower() not in r["message"].lower():
                continue
            out.append(r)
            if len(out) >= limit:
                break
        return out

    def components(self):
        with self.lk:
            return sorted({r["component"] for r in self.buf})

    def clear(self):
        with self.lk:
            self.buf.clear()

RING = Ring()

def setup(config_dir, level="info", retention=7):
    root = logging.getLogger("dimmarr")
    root.setLevel(LEVELS.get(level, logging.INFO))
    root.propagate = False
    for h in list(root.handlers):
        root.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s|%(levelname)s|%(name)s|%(message)s")
    console = logging.StreamHandler()
    console.setFormatter(fmt)
    root.addHandler(console)
    root.addHandler(RING)
    d = os.path.join(config_dir, "logs")
    os.makedirs(d, exist_ok=True)
    fh = logging.handlers.TimedRotatingFileHandler(os.path.join(d, "dimmarr.txt"), when="midnight",
                                                   backupCount=int(retention), encoding="utf-8")
    fh.setFormatter(fmt)
    root.addHandler(fh)
    return root

def set_level(level):
    logging.getLogger("dimmarr").setLevel(LEVELS.get(level, logging.INFO))

def log_files(config_dir):
    d = os.path.join(config_dir, "logs")
    if not os.path.isdir(d):
        return []
    return sorted(({"name": f, "size": os.path.getsize(os.path.join(d, f)),
                    "modified": os.path.getmtime(os.path.join(d, f))} for f in os.listdir(d)
                   if f.startswith("dimmarr.txt")), key=lambda x: -x["modified"])
