"""python -m dimmarr [--config DIR]"""
import argparse, glob, os, signal, sys

def main():
    ap = argparse.ArgumentParser(prog="dimmarr", description="Dims subtitles in dark scenes.")
    ap.add_argument("--config", default=os.environ.get("DIMMARR_CONFIG", "/config"), help="config folder (default /config)")
    args = ap.parse_args()
    os.environ["DIMMARR_CONFIG"] = args.config
    _drop_privileges()
    from .app import App
    from .web import serve
    app = App(args.config)
    app.acquire_lock()
    app.start()
    signal.signal(signal.SIGTERM, lambda *a: (app.stop.set(), sys.exit(0)))
    serve(app)

def _drop_privileges():
    """PUID/PGID like other *arr containers: run as that user when started as root"""
    uid, gid = os.environ.get("PUID"), os.environ.get("PGID")
    if os.geteuid() != 0 or not uid:
        return
    uid, gid = int(uid), int(gid or uid)
    cfg = os.environ["DIMMARR_CONFIG"]
    os.makedirs(cfg, exist_ok=True)
    for d, dirs, files in os.walk(cfg):
        for n in [d] + [os.path.join(d, f) for f in files]:
            try:
                st = os.lstat(n)
                if st.st_uid != uid or st.st_gid != gid:
                    os.lchown(n, uid, gid)
            except OSError:
                pass
    # keep the groups that own the graphics devices, or VAAPI would only work as root
    devices = {os.stat(p).st_gid for p in glob.glob("/dev/dri/*")} - {0, gid}
    os.setgroups([gid] + sorted(devices))
    os.setgid(gid)
    os.setuid(uid)
    os.environ["HOME"] = cfg
    os.umask(int(os.environ.get("UMASK", "022"), 8))

if __name__ == "__main__":
    main()
