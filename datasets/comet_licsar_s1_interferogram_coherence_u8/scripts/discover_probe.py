#!/usr/bin/env python3
"""Resolver used on 2026-12-24 to build sources.tsv / selection_log.tsv (documentation;
not called by download/build/verify). Run from a scratch dir holding tracks/<t>.html
(curl of LiCSAR_products.public/<t>/ for t=1..175). Pass 1: MAXF=6 over all 50
positions; pass 2: MAXF=16 for positions 3,6,7,11,14,19,21,36,37,44,46; pass 3:
MAXF=26 for position 11. Results are time-dependent (newest pairs change daily).

Probe: select one short-baseline geo.cc.tif per frame over ~50 spread tracks.
Network via curl subprocess. Output TSV of candidates with header info and
strip-sampled value stats."""
import datetime as dt
import json
import re
import struct
import subprocess
import sys
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

B = "https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public"
HERE = Path(__file__).resolve().parent
MAXF = int(__import__("os").environ.get("MAXF", "6"))
OUTNAME = __import__("os").environ.get("OUTNAME", "probe_results.json")
EXCLUDE = {"001A_05031_131313", "043A_05221_121313", "050D_05246_131313", "094D_05100_131313"}
FRAME_RE = re.compile(r'href="(\d{3}[AD]_\d{5}_\d{6})/"')
PAIR_RE = re.compile(r'href="(\d{8})_(\d{8})/"')


def curl(args, binary=False):
    r = subprocess.run(["curl", "-s", "--max-time", "120", "--retry", "3"] + args, capture_output=True)
    return r.stdout if binary else r.stdout.decode("utf-8", "replace")


def head(url):
    out = curl(["-I", "-L", url])
    code = None
    info = {}
    for line in out.splitlines():
        if line.startswith("HTTP/"):
            code = line.split()[1]
        elif ":" in line:
            k, v = line.split(":", 1)
            info[k.strip().lower()] = v.strip()
    info["code"] = code
    return info


def tiff_header(url):
    b = curl(["-r", "0-16383", url], binary=True)
    if b[:4] != b"II*\x00":
        return None, "notclassic:" + repr(b[:4])
    off = struct.unpack_from("<I", b, 4)[0]
    n = struct.unpack_from("<H", b, off)[0]
    tags = {}
    sizes = {1: 1, 2: 1, 3: 2, 4: 4, 12: 8, 16: 8}
    fmts = {1: "B", 3: "H", 4: "I", 12: "d", 16: "Q"}
    need = 0
    raw = []
    for i in range(n):
        t, ty, c, v = struct.unpack_from("<HHII", b, off + 2 + 12 * i)
        raw.append((t, ty, c, v, off + 2 + 12 * i + 8))
        if sizes.get(ty, 1) * c > 4:
            need = max(need, v + sizes.get(ty, 1) * c)
    if need > len(b):
        b = curl(["-r", f"0-{need + 16}", url], binary=True)
    for t, ty, c, v, voff in raw:
        sz = sizes.get(ty, 1) * c
        o = voff if sz <= 4 else v
        if ty == 2:
            tags[t] = b[o:o + c].rstrip(b"\0").decode("ascii", "replace")
        elif ty in fmts:
            tags[t] = struct.unpack_from("<" + fmts[ty] * c, b, o)
    return tags, None


def sample_strips(url, tags, npos=16, span=24):
    w, h = tags[256][0], tags[257][0]
    rps = tags.get(278, (h,))[0]
    offs, cnts = tags[273], tags[279]
    ns = len(offs)
    hist = [0] * 256
    for k in range(npos):
        s0 = min(ns - span, (k * (ns - span)) // max(1, npos - 1))
        s0 = max(0, s0)
        s1 = min(ns, s0 + span)
        a, z = offs[s0], offs[s1 - 1] + cnts[s1 - 1]
        b = curl(["-r", f"{a}-{z - 1}", url], binary=True)
        if len(b) != z - a:
            return None
        for s in range(s0, s1):
            d = zlib.decompress(b[offs[s] - a: offs[s] - a + cnts[s]])
            rows = min(rps, h - s * rps)
            if len(d) != rows * w:
                return None
            for r in range(rows):
                row = d[r * w:(r + 1) * w]
                acc = 0
                out = bytearray(w)
                for i, x in enumerate(row):
                    acc = (acc + x) & 255
                    out[i] = acc
                for x in out:
                    hist[x] += 1
    return hist


def days(p):
    d1 = dt.date(int(p[0][:4]), int(p[0][4:6]), int(p[0][6:]))
    d2 = dt.date(int(p[1][:4]), int(p[1][4:6]), int(p[1][6:]))
    return (d2 - d1).days


def probe_frame(track, frame, log):
    html = curl([f"{B}/{track}/{frame}/interferograms/"])
    pairs = sorted(set(PAIR_RE.findall(html)), key=lambda p: (p[1], p[0]), reverse=True)
    short = [p for p in pairs if days(p) in (6, 12)]
    log.append(f"{frame}: pairs={len(pairs)} short={len(short)}")
    tried = 0
    for p in short[:30]:
        if tried >= 4:
            break
        pair = f"{p[0]}_{p[1]}"
        url = f"{B}/{track}/{frame}/interferograms/{pair}/{pair}.geo.cc.tif"
        hd = head(url)
        if hd["code"] != "200":
            log.append(f"  {pair}: no geo.cc.tif ({hd['code']})")
            continue
        tried += 1
        tags, err = tiff_header(url)
        if err:
            log.append(f"  {pair}: {err}")
            continue
        bad = []
        if tags.get(258, (0,))[0] != 8: bad.append(f"bps={tags.get(258)}")
        if tags.get(339, (1,))[0] != 1: bad.append(f"sf={tags.get(339)}")
        if tags.get(277, (1,))[0] != 1: bad.append("spp")
        if tags.get(259, (1,))[0] != 8: bad.append(f"comp={tags.get(259)}")
        if tags.get(317, (1,))[0] != 2: bad.append(f"pred={tags.get(317)}")
        if 322 in tags: bad.append("tiled")
        ps = tags.get(33550, (0, 0))
        if abs(ps[0] - 0.001) > 1e-9 or abs(ps[1] - 0.001) > 1e-9: bad.append(f"ps={ps}")
        if bad:
            log.append(f"  {pair}: bad layout {bad}")
            return {"track": track, "frame": frame, "pair": pair, "status": "badlayout:" + ",".join(bad)}
        hist = sample_strips(url, tags)
        if hist is None:
            log.append(f"  {pair}: strip decode failed")
            continue
        n = sum(hist)
        mx = max(hist) / n
        zf = hist[0] / n
        nd = sum(1 for x in hist if x)
        rec = {"track": track, "frame": frame, "pair": pair, "days": days(p),
               "size": int(hd.get("content-length", 0)), "last_modified": hd.get("last-modified"),
               "width": tags[256][0], "height": tags[257][0], "rps": tags.get(278, (0,))[0],
               "tie": list(tags.get(33922, ())[3:5]), "zf_est": round(zf, 4), "maxshare_est": round(mx, 4),
               "distinct_est": nd, "url": url}
        if mx > 0.6 or nd < 50:
            log.append(f"  {pair}: rejected fill zf={zf:.3f} max={mx:.3f} nd={nd}")
            rec["status"] = "fill"
            return rec
        rec["status"] = "ok"
        log.append(f"  {pair}: ok zf={zf:.3f} size={rec['size']}")
        return rec
    return {"track": track, "frame": frame, "status": "nopair"}


def main():
    plan = []
    for k in range(50):
        t = 1 + (k * 7) // 2
        want = "A" if k % 2 == 0 else "D"
        frames = sorted(set(FRAME_RE.findall((HERE / "tracks" / f"{t}.html").read_text())))
        frames = [f for f in frames if f not in EXCLUDE]
        order = []
        for dirf in ([f for f in frames if f[3] == want], [f for f in frames if f[3] != want]):
            mid = (len(dirf) - 1) // 2
            for d in range(len(dirf)):
                for j in (mid + d, mid - d) if d else (mid,):
                    if 0 <= j < len(dirf) and dirf[j] not in order:
                        order.append(dirf[j])
        plan.append((k, t, want, order))

    def run(item):
        k, t, want, order = item
        log = [f"k={k} track={t} want={want} n={len(order)}"]
        attempts = []
        for f in order[:MAXF]:
            r = probe_frame(t, f, log)
            attempts.append(r)
            if r.get("status") == "ok":
                break
        return k, log, attempts

    results = {}
    only = set(int(x) for x in sys.argv[1].split(',')) if len(sys.argv) > 1 else None
    if only is not None:
        plan = [p for p in plan if p[0] in only]
    with ThreadPoolExecutor(8) as ex:
        for k, log, attempts in ex.map(run, plan):
            print("\n".join(log), flush=True)
            results[k] = attempts
    (HERE / OUTNAME).write_text(json.dumps(results, indent=1))


if __name__ == "__main__":
    main()
