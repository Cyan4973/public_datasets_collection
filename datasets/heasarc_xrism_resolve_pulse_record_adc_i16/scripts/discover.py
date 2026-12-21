#!/usr/bin/env python3
"""Helper for discover.sh: parse HEASARC XRISM listings and choose sources.

Subcommands (all operate on files already fetched by curl in discover.sh):
  obsids   WORK                 -> print "<d>/<obsid>" for every obsid listed in obs/<d>/
  choose   WORK K MIN_MB        -> write WORK/chosen.tsv (K evenly spaced eligible obsids)
  finalize WORK OUT             -> merge HEAD results into OUT (sources.tsv)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

OBS_RE = re.compile(r'href="(\d{9})/"')
PXPR_RE = re.compile(
    r'href="(xa(\d{9})rsl_a0pxpr_uf\.evt\.gz(\.gpg)?)">[^<]*</a>\s+(\d{4}-\d{2}-\d{2} \d{2}:\d{2})\s+([0-9.]+[KMG]?)'
)


def size_mb(s: str) -> float:
    mult = {"K": 1 / 1024, "M": 1.0, "G": 1024.0}
    if s[-1] in mult:
        return float(s[:-1]) * mult[s[-1]]
    return float(s) / (1024 * 1024)


def cmd_obsids(work: Path) -> None:
    for d in range(10):
        p = work / "dirs" / f"{d}.html"
        if not p.is_file():
            continue
        for o in sorted(set(OBS_RE.findall(p.read_text(errors="replace")))):
            print(f"{d}/{o}")


def cmd_choose(work: Path, k: int, min_mb: float) -> None:
    total = public = gpg = missing = small = 0
    eligible = []
    for p in sorted((work / "event_uf").glob("*.html")):
        obsid = p.stem
        total += 1
        hits = [m for m in PXPR_RE.finditer(p.read_text(errors="replace")) if m.group(2) == obsid]
        if not hits:
            missing += 1
            continue
        m = hits[0]
        if m.group(3):
            gpg += 1  # proprietary, GPG-encrypted: skipped
            continue
        public += 1
        if size_mb(m.group(5)) < min_mb:
            small += 1
            continue
        eligible.append((obsid, m.group(1), m.group(4), m.group(5)))
    eligible.sort()
    n = len(eligible)
    if n < k:
        sys.exit(f"only {n} eligible observations (< {k})")
    idx = [((2 * i + 1) * n) // (2 * k) for i in range(k)]
    with open(work / "chosen.tsv", "w") as f:
        for i in idx:
            obsid, name, lm, sz = eligible[i]
            f.write(f"{obsid[0]}/{obsid}\t{name}\t{lm}\t{sz}\n")
    print(
        f"obsids={total} public_pxpr={public} gpg_pxpr={gpg} no_pxpr={missing} "
        f"public_below_{min_mb:g}MB={small} eligible={n} chosen={k}",
        file=sys.stderr,
    )


def cmd_finalize(work: Path, out: Path) -> None:
    rows = []
    for line in (work / "chosen.tsv").read_text().splitlines():
        dpath, name, lm, sz = line.split("\t")
        obsid = dpath.split("/")[1]
        head = (work / "head" / f"{obsid}.txt").read_text(errors="replace")
        length = re.findall(r"(?im)^content-length:\s*(\d+)", head)
        lmod = re.findall(r"(?im)^last-modified:\s*(.+?)\s*$", head)
        if not length:
            sys.exit(f"no Content-Length for {obsid}")
        rows.append((obsid, dpath, name, length[-1], lmod[-1] if lmod else lm))
    with open(out, "w") as f:
        f.write("obsid\tobs_path\tfile\tsize_bytes\tlast_modified\n")
        for r in rows:
            f.write("\t".join(r) + "\n")


def main() -> None:
    cmd = sys.argv[1]
    work = Path(sys.argv[2])
    if cmd == "obsids":
        cmd_obsids(work)
    elif cmd == "choose":
        cmd_choose(work, int(sys.argv[3]), float(sys.argv[4]))
    elif cmd == "finalize":
        cmd_finalize(work, Path(sys.argv[3]))
    else:
        sys.exit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
