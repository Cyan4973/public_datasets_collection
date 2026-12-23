"""Discovery helper for darts_selene_lrs_wfc_ey_spectrum_codes_i8.

Network I/O is done by discover.sh with curl; this script only parses what
curl fetched and writes curl configs / the pinned sources.tsv.

  days     <work> <first> <last> <K>  -> print the K chosen day directories
  heads    <work>                     -> write <work>/heads.cfg (HEAD per file)
  finalize <work> <out_sources.tsv>   -> parse HEAD responses, write sources.tsv

Selection rule (deterministic): of the day directories listed under the
dataset root, take those in [first, last] (inclusive, YYYYMMDD), sorted; with
n of them, take K evenly spaced days at indices floor((2i+1)n/(2K)),
i = 0..K-1. Every LRS_WFC_V010_<yyyymmddhh0000>.cdf listed in each chosen
day's data/ directory is pinned, with its exact Content-Length from HEAD.
"""

import os
import re
import sys

BASE = "https://data.darts.isas.jaxa.jp/pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0"
FILE_RE = re.compile(r'href="(LRS_WFC_V010_(\d{8})(\d{2})0000\.cdf)"')


def chosen_days(work, first, last, k):
    t = open(os.path.join(work, "root.html"), encoding="latin-1").read()
    if "Index of /pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0" not in t:
        sys.exit("bad root listing")
    days = sorted(set(re.findall(r'href="(\d{8})/"', t)))
    win = [d for d in days if first <= d <= last]
    n = len(win)
    if n < k:
        sys.exit(f"only {n} days in window")
    print(f"root lists {len(days)} day dirs ({days[0]}..{days[-1]}); "
          f"{n} in window {first}..{last}; choosing {k}", file=sys.stderr)
    return [win[(2 * i + 1) * n // (2 * k)] for i in range(k)]


def cmd_days(work, first, last, k):
    for d in chosen_days(work, first, last, int(k)):
        print(d)


def day_files(work):
    out = []
    for fn in sorted(os.listdir(os.path.join(work, "days"))):
        d = fn[:8]
        t = open(os.path.join(work, "days", fn), encoding="latin-1").read()
        if f"Index of /pub/pds3/sln-l-lrs-4-wfc-spectrum-v1.0/{d}/data" not in t:
            sys.exit(f"bad day listing {fn}")
        names = sorted(set(m.group(1) for m in FILE_RE.finditer(t)))
        for nm in names:
            if nm[13:21] != d:
                sys.exit(f"{nm} listed under {d}")
            out.append((d, nm))
    return out


def cmd_heads(work):
    os.makedirs(os.path.join(work, "heads"), exist_ok=True)
    with open(os.path.join(work, "heads.cfg"), "w") as f:
        for d, nm in day_files(work):
            hp = os.path.join(work, "heads", nm + ".hdr")
            if os.path.exists(hp) and os.path.getsize(hp) > 0:
                continue
            f.write(f'url = "{BASE}/{d}/data/{nm}"\noutput = "{hp}"\n')


def cmd_finalize(work, out):
    rows = []
    for d, nm in day_files(work):
        h = open(os.path.join(work, "heads", nm + ".hdr"), encoding="latin-1").read()
        if not re.match(r"HTTP/\S+ 200", h):
            sys.exit(f"{nm}: HEAD not 200")
        m = re.findall(r"(?im)^content-length:\s*(\d+)", h)
        if not m:
            sys.exit(f"{nm}: no Content-Length")
        rows.append((d, nm, int(m[-1])))
    with open(out, "w") as f:
        f.write("day\tfile\tsize_bytes\n")
        for d, nm, sz in rows:
            f.write(f"{d}\t{nm}\t{sz}\n")
    days = sorted(set(r[0] for r in rows))
    print(f"pinned {len(rows)} files over {len(days)} days, "
          f"{sum(r[2] for r in rows)} bytes", file=sys.stderr)


if __name__ == "__main__":
    cmd, args = sys.argv[1], sys.argv[2:]
    {"days": cmd_days, "heads": cmd_heads, "finalize": cmd_finalize}[cmd](*args)
