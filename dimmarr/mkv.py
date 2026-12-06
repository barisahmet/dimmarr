"""Reading where subtitle lines sit in an MKV, from its index (the Cues) alone: a few hundred kilobytes, never the
whole video. A player reads a file front to back, so a line stored far behind its moment is shown late or not at
all; Dimmarr checks its own tracks with this."""
import bisect

SEGMENT, SEEKHEAD, SEEK, SEEK_ID, SEEK_POS = 0x18538067, 0x114D9B74, 0x4DBB, 0x53AB, 0x53AC
INFO, TIMESCALE, TRACKS, TRACK, TRACK_NUM, TRACK_TYPE = 0x1549A966, 0x2AD7B1, 0x1654AE6B, 0xAE, 0xD7, 0x83
CUES, CUE_POINT, CUE_TIME, CUE_POS, CUE_TRACK, CUE_CLUSTER = 0x1C53BB6B, 0xBB, 0xB3, 0xB7, 0xF7, 0xF1
CLUSTER = 0x1F43B675
VIDEO, SUBTITLE = 1, 0x11


def _vint(f, max_len, keep_marker):
    b = f.read(1)
    if not b:
        raise EOFError
    n, mask = 1, 0x80
    while n <= max_len and not b[0] & mask:
        mask >>= 1; n += 1
    if n > max_len:
        raise ValueError("bad EBML length")
    raw = b + f.read(n - 1)
    if keep_marker:
        return int.from_bytes(raw, "big"), False
    v = int.from_bytes(bytes([b[0] & (mask - 1)]) + raw[1:], "big")
    return v, v == (1 << (7 * n)) - 1                 # all ones: "unknown size"


def _children(f, start, end):
    pos = start
    while pos < end:
        f.seek(pos)
        try:
            eid, _ = _vint(f, 4, True)
            size, unknown = _vint(f, 8, False)
        except EOFError:
            return
        data = f.tell()
        yield eid, data, end - data if unknown else size
        if unknown:
            return
        pos = data + size


def _uint(f, pos, size):
    f.seek(pos)
    return int.from_bytes(f.read(size), "big")


def subtitle_lags(path):
    """for every subtitle track, in the order of the file's tracks: how many seconds after its moment the latest
    of its lines is stored (0 when all sit in place). None when the file has no usable index."""
    with open(path, "rb") as f:
        f.seek(0, 2); fsize = f.tell()
        seg = next(((p, min(p + z, fsize)) for i, p, z in _children(f, 0, fsize) if i == SEGMENT), None)
        if not seg:
            return None
        found, seek, scale = {}, {}, 1_000_000
        for i, p, z in _children(f, *seg):
            if i == SEEKHEAD:
                for j, p2, z2 in _children(f, p, p + z):
                    if j == SEEK:
                        e = {k: _uint(f, p3, z3) for k, p3, z3 in _children(f, p2, p2 + z2) if k in (SEEK_ID, SEEK_POS)}
                        if SEEK_ID in e and SEEK_POS in e:
                            seek.setdefault(e[SEEK_ID], seg[0] + e[SEEK_POS])
            elif i in (TRACKS, CUES):
                found[i] = (p, z)
            elif i == INFO:
                scale = next((_uint(f, p2, z2) for j, p2, z2 in _children(f, p, p + z) if j == TIMESCALE), scale)
            elif i == CLUSTER:
                break                                  # the rest is found through the SeekHead
        for want in (TRACKS, CUES):
            if want not in found and want in seek:
                f.seek(seek[want])
                eid, _ = _vint(f, 4, True)
                size, _ = _vint(f, 8, False)
                if eid == want:
                    found[want] = (f.tell(), size)
        if TRACKS not in found or CUES not in found:
            return None
        types, order = {}, []
        p, z = found[TRACKS]
        for i, p2, z2 in _children(f, p, p + z):
            if i == TRACK:
                e = {k: _uint(f, p3, z3) for k, p3, z3 in _children(f, p2, p2 + z2) if k in (TRACK_NUM, TRACK_TYPE)}
                if TRACK_NUM in e:
                    types[e[TRACK_NUM]] = e.get(TRACK_TYPE)
                    if e.get(TRACK_TYPE) == SUBTITLE:
                        order.append(e[TRACK_NUM])
        video = next((n for n, t in types.items() if t == VIDEO), None)
        vcues, scues = [], {n: [] for n in order}
        p, z = found[CUES]
        for i, p2, z2 in _children(f, p, p + z):
            if i != CUE_POINT:
                continue
            t, poss = None, []
            for j, p3, z3 in _children(f, p2, p2 + z2):
                if j == CUE_TIME:
                    t = _uint(f, p3, z3) * scale / 1e9
                elif j == CUE_POS:
                    e = {k: _uint(f, p4, z4) for k, p4, z4 in _children(f, p3, p3 + z3) if k in (CUE_TRACK, CUE_CLUSTER)}
                    if CUE_TRACK in e and CUE_CLUSTER in e:
                        poss.append((e[CUE_TRACK], e[CUE_CLUSTER]))
            if t is None:
                continue
            for n, c in poss:
                if n == video:
                    vcues.append((c, t))
                elif n in scues:
                    scues[n].append((t, c))
    if not vcues:
        return None
    vcues.sort()
    where, latest, m = [], [], 0.0
    for c, t in vcues:
        m = max(m, t); where.append(c); latest.append(m)
    out = []
    for n in order:
        worst = 0.0
        for t, c in scues[n]:
            k = bisect.bisect_right(where, c) - 1     # the picture stored at or before this line's cluster
            if k >= 0:
                worst = max(worst, latest[k] - t)
        out.append(round(worst, 1))
    return out
