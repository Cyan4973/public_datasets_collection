#!/usr/bin/env python3
"""Pin the day list (sources.tsv) for the Odyssey GRS EDR raw gamma spectra recipe.

Run once by the recipe author (not by download.sh). Network I/O uses curl.

Rule, for every calendar month 2002-07 .. 2009-09 (after boom deployment on
2002-06-08 and up to the last archived gamma day, 2009-09-30):
  1. candidate days = gamma_spectra_YYYYMMDD products listed in the collection
     inventory collection_data_science_raw_inventory.csv, ordered by
     |day - 15| (ties: earlier day first);
  2. fetch the day's PDS3 label (~2 KB); require RECORD_BYTES = ROW_BYTES =
     33075, FILE_RECORDS = ROWS >= 2 * WINDOW, PRODUCT_TYPE GAMMA_SPECTRA,
     ^STRUCTURE GAMMA_SPECTRA_COLS.FMT;
  3. window = WINDOW contiguous rows starting at FILE_RECORDS // 2 - WINDOW // 2;
  4. range-GET three probe rows (window first, middle, last; 33,075 bytes
     each): require HTTP 206 with content-range total = FILE_RECORDS * 33075,
     UTC date = the day, BAD_CODE = 0, FIRST_CHAN = 0, LAST_CHAN = 16383,
     every channel 0..16382 <= 255, and a first-to-last UTC span of at most
     1.10 * (WINDOW - 1) * 19.75 s (no gap inside the window);
  5. the first candidate passing all checks is pinned; a month with no passing
     day among its first MAX_TRIES candidates is left out (logged).

Output columns: day, year, file_records, dat_bytes, start_row, window_rows,
lbl_bytes, lbl_sha256, probe_first_utc, probe_last_utc, tries.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

BASE = "https://pds-geosciences.wustl.edu/ody/ody-m-grs-2-edr-v1/odge1_xxxx"
INVENTORY = BASE + "/collection_data_science_raw_inventory.csv"
ROW = 33075
WINDOW = 128
ACCUM_S = 19.75
MAX_TRIES = 6
FIRST_MONTH = (2002, 7)
LAST_MONTH = (2009, 9)


def curl(url: str, out: Path, rng: str | None = None) -> tuple[int, str]:
    hdr = out.with_suffix(out.suffix + ".hdr")
    cmd = ["curl", "-sS", "-L", "--max-time", "120", "--retry", "5", "--retry-delay", "3",
           "-D", str(hdr), "-o", str(out), "-w", "%{http_code}"]
    if rng:
        cmd += ["-r", rng]
    cmd.append(url)
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    code = int(res.stdout.strip() or 0)
    headers = hdr.read_text(errors="replace") if hdr.exists() else ""
    return code, headers


def label_value(text: str, key: str) -> str:
    m = re.search(r"^\s*" + re.escape(key) + r"\s*=\s*(.+?)\s*$", text, re.M)
    return m.group(1).strip().strip('"') if m else ""


def probe_row(b: bytes, day: str) -> tuple[str, str]:
    if len(b) != ROW:
        return "", f"row_len={len(b)}"
    utc = b[24:47].decode("ascii", "replace")
    bad, = struct.unpack(">I", b[273:277])
    fc, lc = struct.unpack(">HH", b[281:285])
    spec = struct.unpack(">16384H", b[307:ROW])
    d = f"{day[0:4]}-{day[4:6]}-{day[6:8]}"
    if not utc.startswith(d):
        return utc, f"utc={utc}"
    if bad != 0:
        return utc, f"bad_code={bad}"
    if fc != 0 or lc != 16383:
        return utc, f"chan={fc}-{lc}"
    if max(spec[:16383]) > 255:
        return utc, f"max={max(spec[:16383])}"
    if sum(spec[:16383]) == 0:
        return utc, "empty"
    return utc, ""


def parse_utc(s: str) -> dt.datetime:
    return dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S")


def try_day(day: str, tmp: Path) -> tuple[dict | None, str]:
    year = day[:4]
    lbl = tmp / f"{day}.lbl"
    code, _ = curl(f"{BASE}/{year}/{day}/gamma_spectra_{day}.lbl", lbl)
    if code != 200:
        return None, f"lbl_http={code}"
    raw = lbl.read_bytes()
    text = raw.decode("ascii", "replace")
    try:
        rb = int(label_value(text, "RECORD_BYTES"))
        fr = int(label_value(text, "FILE_RECORDS"))
        rows = int(label_value(text, "ROWS"))
        rowb = int(label_value(text, "ROW_BYTES"))
    except ValueError:
        return None, "lbl_parse"
    if rb != ROW or rowb != ROW or rows != fr:
        return None, f"lbl_layout rb={rb} rows={rows} fr={fr}"
    if label_value(text, "PRODUCT_TYPE") != "GAMMA_SPECTRA" or label_value(text, "^STRUCTURE") != "GAMMA_SPECTRA_COLS.FMT":
        return None, "lbl_type"
    if fr < 2 * WINDOW:
        return None, f"short file_records={fr}"
    start = fr // 2 - WINDOW // 2
    total = fr * ROW
    utcs = []
    for r in (start, start + WINDOW // 2, start + WINDOW - 1):
        out = tmp / f"{day}_{r}.bin"
        code, headers = curl(f"{BASE}/{year}/{day}/gamma_spectra_{day}.dat", out, f"{r * ROW}-{(r + 1) * ROW - 1}")
        want = f"content-range: bytes {r * ROW}-{(r + 1) * ROW - 1}/{total}"
        if code != 206 or want not in headers.lower():
            return None, f"range_http={code} (expected {want})"
        utc, why = probe_row(out.read_bytes(), day)
        out.unlink()
        if why:
            return None, f"row{r}:{why}"
        utcs.append(utc)
    span = (parse_utc(utcs[2]) - parse_utc(utcs[0])).total_seconds()
    if not (0 < span <= 1.10 * (WINDOW - 1) * ACCUM_S):
        return None, f"span={span}"
    return {
        "day": day, "year": year, "file_records": fr, "dat_bytes": total, "start_row": start,
        "window_rows": WINDOW, "lbl_bytes": len(raw), "lbl_sha256": hashlib.sha256(raw).hexdigest(),
        "probe_first_utc": utcs[0], "probe_last_utc": utcs[2],
    }, ""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", required=True)
    args = ap.parse_args()
    with tempfile.TemporaryDirectory(prefix="grs_discover_") as td:
        tmp = Path(td)
        inv = tmp / "inventory.csv"
        code, _ = curl(INVENTORY, inv)
        if code != 200:
            print(f"FATAL inventory http={code}", file=sys.stderr)
            return 1
        days = sorted(set(re.findall(r"data_science_raw:gamma_spectra_(\d{8})::", inv.read_text())))
        print(f"inventory gamma days={len(days)} first={days[0]} last={days[-1]}", flush=True)
        by_month: dict[tuple[int, int], list[str]] = {}
        for d in days:
            by_month.setdefault((int(d[:4]), int(d[4:6])), []).append(d)
        pinned = []
        y, m = FIRST_MONTH
        while (y, m) <= LAST_MONTH:
            cands = sorted(by_month.get((y, m), []), key=lambda d: (abs(int(d[6:8]) - 15), d))
            got = None
            for i, d in enumerate(cands[:MAX_TRIES]):
                row, why = try_day(d, tmp)
                if row:
                    row["tries"] = i + 1
                    got = row
                    print(f"pin {d} start={row['start_row']} fr={row['file_records']} {row['probe_first_utc']}", flush=True)
                    break
                print(f"skip {d}: {why}", flush=True)
            if not got:
                print(f"month {y}-{m:02d}: no day pinned ({len(cands)} candidates)", flush=True)
            else:
                pinned.append(got)
            m += 1
            if m == 13:
                y, m = y + 1, 1
    cols = ["day", "year", "file_records", "dat_bytes", "start_row", "window_rows", "lbl_bytes",
            "lbl_sha256", "probe_first_utc", "probe_last_utc", "tries"]
    with open(args.out, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in pinned:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")
    print(f"pinned days={len(pinned)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
