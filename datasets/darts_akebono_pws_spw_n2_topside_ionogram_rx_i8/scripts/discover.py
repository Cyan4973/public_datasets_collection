"""Discovery helper for darts_akebono_pws_spw_n2_topside_ionogram_rx_i8.

Network I/O is done by discover.sh with curl; this script only parses what
curl fetched and writes curl configs / the pinned sources.tsv.

  days      <work>                    -> print day paths (YYYY/YYYYMMDD) from year listings
  candidates <work> <cap>             -> write <work>/candidates.tsv and <work>/gain_probe.cfg
  finalize  <work> <out_sources.tsv>  -> parse gain range probes, write sources.tsv

Selection rule (deterministic): for each day directory that lists at least one
ak_h1_pws_spw_<YYYYMMDD>_<hhmmss>_n2_v01.cdf, sort its n2 files by name (= time)
and take K = min(n, cap) evenly spaced files, indices floor((i + 0.5) * n / K)
for i in 0..K-1. Each candidate's Gain is read from a 664-byte HTTP range
(bytes 30851-31514 = the Gain VXR and its VVR; the layout is identical in every
probed n2 file and is verified here record-by-record). Only candidates whose
256 Gain values are all -20 dB are pinned (see README, "Gain state").
"""

import os
import re
import struct
import sys

BASE = "https://data.darts.isas.jaxa.jp/pub/akebono/pws/SPW"
YEARS = ["1989", "1990", "1991", "1992", "1993", "1994", "1995", "1996",
         "1997", "1998", "1999", "2000", "2001", "2015"]
N2_RE = re.compile(r'href="(ak_h1_pws_spw_(\d{8})_(\d{6})_n2_v01\.cdf)"')
SIZE_RE = re.compile(
    r'href="(ak_h1_pws_spw_\d{8}_\d{6}_n2_v01\.cdf)">[^<]*</a>\s*</td>'
    r'<td align="right">[^<]*</td><td align="right">\s*([^<]*?)\s*</td>')
FILE_SIZE = 73055
GAIN_RANGE = (30851, 31514)  # inclusive
KEEP_GAIN = -20


def day_paths(work):
    out = []
    for y in YEARS:
        p = os.path.join(work, "years", f"{y}.html")
        t = open(p, encoding="latin-1").read()
        if f"Index of /pub/akebono/pws/SPW/{y}" not in t:
            sys.exit(f"bad year listing {p}")
        for d in sorted(set(re.findall(r'href="(\d{8})/"', t))):
            if not d.startswith(y):
                sys.exit(f"day {d} in year {y}")
            out.append(f"{y}/{d}")
    return out


def cmd_days(work):
    for d in day_paths(work):
        print(d)


def cmd_candidates(work, cap):
    cap = int(cap)
    rows = []
    n2_days = 0
    n2_files = 0
    for dp in day_paths(work):
        y, d = dp.split("/")
        p = os.path.join(work, "days", f"{d}.html")
        t = open(p, encoding="latin-1").read()
        if f"Index of /pub/akebono/pws/SPW/{dp}" not in t:
            sys.exit(f"bad day listing {p}")
        names = sorted({m.group(1) for m in N2_RE.finditer(t) if m.group(2) == d})
        sizes = dict(SIZE_RE.findall(t))
        if not names:
            continue
        n2_days += 1
        n2_files += len(names)
        n = len(names)
        k = min(n, cap)
        for i in range(k):
            name = names[(2 * i + 1) * n // (2 * k)]
            if sizes.get(name) != "71K":
                sys.exit(f"{name}: listed size {sizes.get(name)!r}, expected 71K")
            rows.append((y, d, name))
    with open(os.path.join(work, "candidates.tsv"), "w") as fh:
        for r in rows:
            fh.write("\t".join(r) + "\n")
    os.makedirs(os.path.join(work, "gain"), exist_ok=True)
    with open(os.path.join(work, "gain_probe.cfg"), "w") as fh:
        for y, d, name in rows:
            out = os.path.join(work, "gain", name + ".gain")
            if os.path.exists(out) and os.path.getsize(out) == GAIN_RANGE[1] - GAIN_RANGE[0] + 1:
                continue
            fh.write(f'url = "{BASE}/{y}/{d}/{name}"\n')
            fh.write(f'range = "{GAIN_RANGE[0]}-{GAIN_RANGE[1]}"\n')
            fh.write(f'output = "{out}"\n')
    print(f"n2_days={n2_days} n2_files={n2_files} candidates={len(rows)} cap={cap}",
          file=sys.stderr)


def parse_gain(blob):
    """Gain VXR (140 B) at 30851 + VVR (524 B) at 30991; return 256 INT1 gains."""
    if len(blob) != GAIN_RANGE[1] - GAIN_RANGE[0] + 1:
        raise ValueError(f"range has {len(blob)} bytes")
    size, rtype, nxt, nent, nused = struct.unpack(">qiqii", blob[0:28])
    if (size, rtype, nxt, nent, nused) != (140, 6, 0, 7, 1):
        raise ValueError(f"unexpected Gain VXR header {(size, rtype, nxt, nent, nused)}")
    first = struct.unpack(">i", blob[28:32])[0]
    last = struct.unpack(">i", blob[28 + 28:32 + 28])[0]
    off = struct.unpack(">q", blob[28 + 56:28 + 64])[0]
    if (first, last, off) != (0, 511, 30991):
        raise ValueError(f"unexpected Gain VXR entry {(first, last, off)}")
    v = blob[140:]
    vsize, vtype = struct.unpack(">qi", v[0:12])
    if (vsize, vtype) != (524, 7):
        raise ValueError(f"unexpected Gain VVR {(vsize, vtype)}")
    return list(struct.unpack(">256b", v[12:12 + 256]))


def cmd_finalize(work, out_path):
    rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(work, "candidates.tsv"))]
    kept = []
    gains = {}
    for y, d, name in rows:
        p = os.path.join(work, "gain", name + ".gain")
        g = parse_gain(open(p, "rb").read())
        s = set(g)
        key = "mixed" if len(s) > 1 else str(g[0])
        gains[key] = gains.get(key, 0) + 1
        if s == {KEEP_GAIN}:
            kept.append((y, d, name))
    days = sorted({r[1] for r in kept})
    years = {}
    for r in kept:
        years[r[0]] = years.get(r[0], 0) + 1
    with open(out_path, "w") as fh:
        fh.write("year\tday\tfile\tsize_bytes\tgain_db\n")
        for y, d, name in kept:
            fh.write(f"{y}\t{d}\t{name}\t{FILE_SIZE}\t{KEEP_GAIN}\n")
    print(f"candidate gain states: {gains}", file=sys.stderr)
    print(f"pinned files={len(kept)} days={len(days)} per-year={sorted(years.items())}",
          file=sys.stderr)


if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "days":
        cmd_days(sys.argv[2])
    elif cmd == "candidates":
        cmd_candidates(sys.argv[2], sys.argv[3])
    elif cmd == "finalize":
        cmd_finalize(sys.argv[2], sys.argv[3])
    else:
        sys.exit(f"unknown command {cmd}")
