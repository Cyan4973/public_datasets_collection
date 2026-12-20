#!/usr/bin/env python3
"""Shared helpers for the NSIDC G02172 NIC weekly total-concentration recipe.

Pure standard library. Used by download.sh (listing parse, payload validation)
and build.sh. verify.sh re-derives its checks independently and does not import
this module.

Code table (G02172 user guide v1.0, Table 1 "EASE-Grid ... Data File Values",
which section 1.1.1.1 says applies to the weekly .bin files):
    0..100 step 5  ice concentration in percent (multiples of 5)
    108            fast ice
    157            undigitized (SIGRID code; appears in some early charts)
    253            areas not covered
    254            land
The ancillary spreadsheet sea-ice-charts-WMO-interpretation.xlsx (rev.
2006-08-17) labels 253 = unknown, 254 = no data, 255 = land and omits 157.
255 is kept in the allowed set because that spreadsheet documents it, although
it has not been observed in any probed chart.
"""
from __future__ import annotations

import hashlib
import re
import sys
from collections import Counter
from pathlib import Path

ROWS = 361
COLS = 361
CHART_BYTES = ROWS * COLS  # 130,321
EXPECTED_FILES = 1706
FIRST_FILE = "nic_weekly_1972_01_03_tot.v0.bin"
LAST_FILE = "nic_weekly_2007_12_31_tot.v0.bin"
# sha256 of "".join(f"{name}\t{listed_size}\n" for sorted *_tot.v0.bin rows)
INVENTORY_SHA256 = "13cd5dce6e38a7b3f68b11ac58b55c5168aecc7d71fe2359f533199d3a2e4b75"

CONCENTRATION_CODES = frozenset(range(0, 101, 5))
SPECIAL_CODES = frozenset({108, 157, 253, 254, 255})
ALLOWED_CODES = CONCENTRATION_CODES | SPECIAL_CODES

NAME_RE = re.compile(r"^nic_weekly_(\d{4})_(\d{2})_(\d{2})_tot\.v0\.bin$")
ROW_RE = re.compile(
    r'<a href="(nic_weekly_\d{4}_\d{2}_\d{2}_tot\.v0\.bin)">[^<]*</a>\s+'
    r"(\d{2}-[A-Za-z]{3}-\d{4}) (\d{2}:\d{2})\s+(\d+)"
)


def chart_date(name: str) -> str:
    m = NAME_RE.match(name)
    if not m:
        raise ValueError(f"unexpected chart file name: {name}")
    return f"{m.group(1)}-{m.group(2)}-{m.group(3)}"


def parse_listing(html: str) -> list[tuple[str, int, str]]:
    rows = [(m.group(1), int(m.group(4)), f"{m.group(2)} {m.group(3)}") for m in ROW_RE.finditer(html)]
    rows.sort()
    return rows


def inventory_text(rows: list[tuple[str, int, str]]) -> str:
    return "".join(f"{name}\t{size}\n" for name, size, _ in rows)


def check_chart(data: bytes, label: str) -> Counter:
    """Return the code histogram or raise ValueError for an invalid chart."""
    if len(data) != CHART_BYTES:
        raise ValueError(f"{label}: size {len(data)} != {CHART_BYTES} (HTML error page or truncation?)")
    hist = Counter(data)
    bad = sorted(set(hist) - ALLOWED_CODES)
    if bad:
        raise ValueError(f"{label}: undocumented codes {bad}")
    conc = [c for c in hist if c in CONCENTRATION_CODES or c == 108]
    if len(conc) < 2:
        raise ValueError(f"{label}: degenerate chart, ice codes present {sorted(conc)}")
    if 254 not in hist:
        raise ValueError(f"{label}: no land (254) cells; not a Na25 chart grid")
    return hist


def cmd_listing(html_path: str, out_tsv: str) -> None:
    rows = parse_listing(Path(html_path).read_text(encoding="utf-8", errors="replace"))
    if len(rows) != EXPECTED_FILES:
        raise SystemExit(f"listing has {len(rows)} *_tot.v0.bin rows, expected {EXPECTED_FILES}")
    names = [r[0] for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("duplicate names in listing")
    if names[0] != FIRST_FILE or names[-1] != LAST_FILE:
        raise SystemExit(f"listing range {names[0]}..{names[-1]} unexpected")
    bad = [r for r in rows if r[1] != CHART_BYTES]
    if bad:
        raise SystemExit(f"{len(bad)} listed charts not {CHART_BYTES} bytes, e.g. {bad[:3]}")
    for name in names:
        chart_date(name)
    digest = hashlib.sha256(inventory_text(rows).encode("ascii")).hexdigest()
    if digest != INVENTORY_SHA256:
        raise SystemExit(f"inventory sha256 {digest} != pinned {INVENTORY_SHA256}; upstream listing changed")
    with open(out_tsv, "w", encoding="ascii") as fh:
        fh.write("filename\tchart_date\tlisted_size\tlisted_mtime\n")
        for name, size, mtime in rows:
            fh.write(f"{name}\t{chart_date(name)}\t{size}\t{mtime}\n")
    print(f"inventory ok rows={len(rows)} sha256={digest}")


def cmd_validate(chart_dir: str, inventory_tsv: str, missing_out: str) -> None:
    """Validate *.part and final files; promote valid .part files; list missing."""
    d = Path(chart_dir)
    lines = Path(inventory_tsv).read_text(encoding="ascii").splitlines()[1:]
    names = [ln.split("\t")[0] for ln in lines]
    missing: list[str] = []
    ok = 0
    for name in names:
        final = d / name
        part = d / (name + ".part")
        if part.exists():
            try:
                check_chart(part.read_bytes(), name)
            except ValueError as exc:
                print(f"reject {exc}", file=sys.stderr)
                part.unlink()
            else:
                part.replace(final)
        if final.exists():
            try:
                check_chart(final.read_bytes(), name)
            except ValueError as exc:
                print(f"reject cached {exc}", file=sys.stderr)
                final.unlink()
                missing.append(name)
                continue
            ok += 1
        else:
            missing.append(name)
    Path(missing_out).write_text("".join(n + "\n" for n in missing), encoding="ascii")
    print(f"validated ok={ok} missing={len(missing)}")


def cmd_sha256(chart_dir: str, inventory_tsv: str, out_tsv: str) -> None:
    d = Path(chart_dir)
    lines = Path(inventory_tsv).read_text(encoding="ascii").splitlines()[1:]
    total = 0
    with open(out_tsv, "w", encoding="ascii") as fh:
        fh.write("filename\tsize\tsha256\n")
        for ln in lines:
            name = ln.split("\t")[0]
            data = (d / name).read_bytes()
            total += len(data)
            fh.write(f"{name}\t{len(data)}\t{hashlib.sha256(data).hexdigest()}\n")
    print(f"sha256 manifest files={len(lines)} bytes={total}")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "listing" and len(sys.argv) == 4:
        cmd_listing(sys.argv[2], sys.argv[3])
    elif cmd == "validate" and len(sys.argv) == 5:
        cmd_validate(sys.argv[2], sys.argv[3], sys.argv[4])
    elif cmd == "sha256" and len(sys.argv) == 5:
        cmd_sha256(sys.argv[2], sys.argv[3], sys.argv[4])
    else:
        raise SystemExit("usage: nic_chart.py listing HTML OUT_TSV | validate DIR INV MISSING | sha256 DIR INV OUT")
