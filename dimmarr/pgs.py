"""Picture subtitles (PGS, the Blu-ray kind; .sup files). They are images, so there is no text to recolor, but
every image is drawn with a small palette of colors, and a palette can be made darker.

A .sup file is a list of segments: "PG", a display time (4 bytes, in 1/90000 s), a decode time, a type, a length,
the data. One change on screen is a "display set": a PCS segment (what is shown), then palettes (PDS), images
(ODS) and END. A display set whose PCS lists no image clears the screen. Most sets start from nothing ("epoch
start", "acquisition point") and bring everything they need. A "normal" set changes what is there: a second line
appears, or a few palette entries change for a fade. An "acquisition point" may also repeat the picture that is
on screen, so that a player that jumps into the film has something to show."""
import struct

PDS, ODS, PCS, WDS, END = 0x14, 0x15, 0x16, 0x17, 0x80

def _sets(data):
    """the display sets in the order they are shown:
    [(seconds, shows a picture, starts from nothing, [(offset, length) of the color entries of each palette])]
    Some discs hold a set ahead of its time (and MKV files made from them too): the order here is by time, the
    file keeps its own."""
    out, i = [], 0
    while i + 13 <= len(data):
        if data[i:i + 2] != b"PG":
            raise ValueError(f"not a PGS subtitle (byte {i})")
        pts, kind, size = struct.unpack_from(">I4xBH", data, i + 2)
        off = i + 13
        if off + size > len(data):
            break                       # a last segment that was cut off
        if kind == PCS:
            full = size >= 11
            out.append((pts / 90000.0, full and data[off + 10] > 0, data[off + 7] if full else 0, []))
        elif kind == PDS and out:
            out[-1][3].append((off + 2, size - 2))
        i = off + size
    out.sort(key=lambda s: s[0])        # stable: sets of the same moment keep their order
    sets, on = [], False
    for t, shown, state, pals in out:
        # a new picture: an epoch start, or an acquisition point on an empty screen (one that comes while a
        # picture is up repeats it, or follows it without a break: either way it keeps that picture's brightness)
        sets.append((t, shown, shown and (state & 0x80 != 0 or (state & 0x40 != 0 and not on)), pals))
        on = shown
    return sets

def cues(data):
    """[(start, end, "")], one for every new picture: from the moment it appears until the screen is cleared or
    the next new picture comes. What other sets change meanwhile belongs to it."""
    sets = _sets(data)
    out = []
    for n, (t, shown, fresh, _) in enumerate(sets):
        if shown and fresh:
            end = next((t2 for t2, shown2, fresh2, _ in sets[n + 1:] if not shown2 or fresh2), t + 5.0)
            out.append((t, min(max(end, t), t + 60.0), ""))       # a missing "clear" must not stretch it forever
    return out

def _times(y, cr, cb, k):
    """one palette color (YCrCb as on HD discs: BT.709, limited range) multiplied by k = (r, g, b), each 0..1"""
    yy, pr, pb = (y - 16) / 219, (cr - 128) / 224, (cb - 128) / 224
    r, g, b = (yy + 1.5748 * pr) * k[0], (yy - 0.1873 * pb - 0.4681 * pr) * k[1], (yy + 1.8556 * pb) * k[2]
    yy = 0.2126 * r + 0.7152 * g + 0.0722 * b
    def byte(x, lo):
        return max(lo, min(255, round(x)))
    return byte(16 + 219 * yy, 16), byte(128 + 224 * (r - yy) / 1.5748, 0), byte(128 + 224 * (b - yy) / 1.8556, 0)

def dim(data, colors):
    """the same file with darker palettes; nothing else changes, not a byte moves.
    colors[n] = (r, g, b), each 0..1: what the n-th picture (as cues() counts them) is multiplied by; white text
    comes out in exactly that color. Every palette up to the next new picture gets the same factor, whatever
    set it comes in, so a set that only sends some entries (a fade) stays in step with the rest. Black (outlines)
    and how see-through a color is stay as they are."""
    out = bytearray(data)
    n, k, memo = -1, (1, 1, 1), {}
    for t, shown, fresh, pals in _sets(data):
        if shown and fresh:
            n += 1
            k = tuple(colors[n])
        if k == (1, 1, 1):
            continue
        for off, size in pals:
            for e in range(off, off + size - 4, 5):                # entries: id, Y, Cr, Cb, alpha
                ycc = bytes(out[e + 1:e + 4])
                if ycc[0] > 16:
                    if (ycc, k) not in memo:
                        memo[ycc, k] = bytes(_times(*ycc, k))
                    out[e + 1:e + 4] = memo[ycc, k]
    return bytes(out)
