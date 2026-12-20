#!/usr/bin/env python3
"""Selection helper for discover.sh (pure stdlib, parses what curl fetched).

  candidates --year-html F --lists DIR --out TSV
      Parse the 2023 day-directory listing and each day's ionogram/ listing;
      emit one row per (listed day, even UT hour) slot with the target file
      BC840_2023DDDHH0005.MMM, its listing size and mtime, and a provisional
      status: 'probe' (listed, 48K), 'missing' (not listed) or
      'listing_size_<S>' (another sounding program).
  assemble --candidates TSV --probes DIR --helper mmm.py --out sources.tsv
      Empty fields are written as '-'. Combine with the 64-byte range probes (<file>.hdr / <file>.bin): exact
      size from Content-Range must be 49152 and the block-0 preface must pass
      mmm.py preface-check (date/time = file name, upper frequency 19 MHz and
      the other program pins); otherwise the slot gets a skip status.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

BASE = "https://data.ngdc.noaa.gov/instruments/remote-sensing/active/profilers-sounders/ionosonde/data/BC840/2023/individual"
HOURS = [f"{h:02d}" for h in range(0, 24, 2)]
ROW_RE = re.compile(
    r'href="(BC840_2023(\d{3})(\d{6})\.MMM)">[^<]*</a></td><td align="right">\s*([^<]*?)\s*</td><td align="right">\s*([^<]*?)\s*</td>'
)
COLS = ["doy", "hour", "filename", "url", "listing_mtime", "listing_size", "status", "size_bytes", "sha256"]


def candidates(args) -> int:
    year = Path(args.year_html).read_text(encoding="utf-8", errors="replace")
    days = sorted(set(re.findall(r'href="(\d{3})/"', year)))
    if len(days) < 300:
        sys.exit(f"FATAL: only {len(days)} day directories listed")
    out = []
    for doy in days:
        listing = Path(args.lists) / f"{doy}.html"
        text = listing.read_text(encoding="utf-8", errors="replace")
        if "Index of" not in text:
            sys.exit(f"FATAL: {listing} is not a directory listing")
        rows = {m.group(1): (m.group(4), m.group(5)) for m in ROW_RE.finditer(text)}
        for hh in HOURS:
            fname = f"BC840_2023{doy}{hh}0005.MMM"
            url = f"{BASE}/{doy}/ionogram/{fname}"
            if fname not in rows:
                out.append([doy, hh, fname, url, "", "", "missing", "", ""])
                continue
            mtime, size = rows[fname]
            status = "probe" if size == "48K" else f"listing_size_{size}"
            out.append([doy, hh, fname, url, mtime, size, status, "", ""])
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLS) + "\n")
        for row in out:
            fh.write("\t".join(row) + "\n")
    print(f"{len(days)} days, {len(out)} slots, {sum(r[6] == 'probe' for r in out)} to probe")
    return 0


def assemble(args) -> int:
    lines = Path(args.candidates).read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    probes = Path(args.probes)
    out = []
    counts: dict[str, int] = {}
    for line in lines[1:]:
        row = dict(zip(header, line.split("\t")))
        if row["status"] == "probe":
            hdr = probes / (row["filename"] + ".hdr")
            binf = probes / (row["filename"] + ".bin")
            if not hdr.exists() or not binf.exists():
                sys.exit(f"FATAL: probe output missing for {row['filename']}")
            m = re.findall(r"(?im)^content-range:\s*bytes\s+0-63/(\d+)", hdr.read_text(encoding="latin-1"))
            if not m:
                sys.exit(f"FATAL: no Content-Range for {row['filename']}")
            total = int(m[-1])
            if total != 49152:
                row["status"] = f"size_{total}"
            else:
                res = subprocess.run(
                    [sys.executable, "-I", args.helper, "preface-check", "--file", str(binf), "--name", row["filename"]],
                    capture_output=True, text=True,
                )
                if res.returncode == 0:
                    row["status"] = "selected"
                    row["size_bytes"] = "49152"
                else:
                    reason = res.stdout.strip().replace("\t", " ")
                    if "byte 39" in reason:
                        reason = f"upper_freq_1{binf.read_bytes()[39]}MHz_program"
                    row["status"] = "preface_reject:" + re.sub(r"\s+", "_", reason)[:80]
        counts[row["status"].split(":")[0]] = counts.get(row["status"].split(":")[0], 0) + 1
        out.append(row)
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("\t".join(COLS) + "\n")
        for row in out:
            fh.write("\t".join(row.get(c, "") or "-" for c in COLS) + "\n")
    for k in sorted(counts):
        print(f"{k}\t{counts[k]}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates")
    p.add_argument("--year-html", required=True)
    p.add_argument("--lists", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("assemble")
    p.add_argument("--candidates", required=True)
    p.add_argument("--probes", required=True)
    p.add_argument("--helper", required=True)
    p.add_argument("--out", required=True)
    args = ap.parse_args()
    return candidates(args) if args.cmd == "candidates" else assemble(args)


if __name__ == "__main__":
    sys.exit(main())
