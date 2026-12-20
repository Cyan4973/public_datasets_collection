#!/usr/bin/env python3
"""Independent re-derivation of every EIS Fe XII 195 window sample.

Does not import eis_fits.py: it inflates each pinned file in one go with the gzip
module, walks the header cards with its own regex parser, locates the window column
from the TFORM list, unpacks rows with struct ('>Nh'), re-applies the value policy
(0 -> file must be absent; <0 or >16383 fatal; median >= 400, >= 64 distinct, max >
median) and byte-compares the result with the emitted sample. It also checks the
index fields, uniqueness, manifest totals and the realized scope.
"""
from __future__ import annotations

import argparse
import base64
import csv
import gzip
import hashlib
import json
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16"
SERIES_ID = "eis_l0_fexii195_window_dn_i16"
CARD_RE = re.compile(r"^([A-Z0-9_-]{1,8})\s*=\s*('(?:[^']|'')*'|[^/]*)")
WIN_RE = re.compile(r"^fe xii 195\.\d{2,3}$", re.I)
MIN_SAMPLES, MIN_YEARS, MIN_STUDIES = 100, 15, 40
INDEX_FIELDS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count")


def header(buf: bytes, pos: int) -> tuple[dict, int]:
    h = {}
    while True:
        blk = buf[pos:pos + 2880]
        if len(blk) != 2880:
            raise ValueError("truncated header")
        pos += 2880
        for k in range(36):
            card = blk[80 * k:80 * k + 80].decode("latin-1")
            if card.startswith("END") and not card[3:].strip():
                return h, pos
            m = CARD_RE.match(card)
            if m and m.group(1) not in h:
                v = m.group(2).strip()
                if v.startswith("'"):
                    v = v[1:-1].replace("''", "'").rstrip()
                h[m.group(1)] = v
    # unreachable


def decode(path: Path) -> tuple[dict, list[int], bytes]:
    with gzip.open(path, "rb") as fh:
        buf = fh.read()
    p, pos = header(buf, 0)
    t, pos = header(buf, pos)
    checks = {"INSTRUME": "EIS", "DATATYPE": "Science", "SLIT_ID": '2"', "COMPMOD": "3", "BITC_VER": "7",
              "XOCB": "1", "YOCB": "1", "NAXIS": "0"}
    for k, v in checks.items():
        if p.get(k) != v:
            raise ValueError(f"primary {k}={p.get(k)!r}")
    if p.get("RESCUED") == "T" or t.get("XTENSION") != "BINTABLE" or t.get("EXTNAME") != "DATA":
        raise ValueError("RESCUED or extension mismatch")
    naxis1, naxis2 = int(t["NAXIS1"]), int(t["NAXIS2"])
    size = {"L": 1, "B": 1, "I": 2, "J": 4, "K": 8, "A": 1, "E": 4, "D": 8}
    off, col = 0, None
    for n in range(1, int(t["TFIELDS"]) + 1):
        m = re.fullmatch(r"(\d*)([A-Z])", t[f"TFORM{n}"].strip())
        rep = int(m.group(1) or 1)
        if WIN_RE.match(t.get(f"TTYPE{n}", "").strip()):
            if col is not None:
                raise ValueError("two Fe XII 195 windows")
            if m.group(2) != "I" or f"TZERO{n}" in t or f"TSCAL{n}" in t:
                raise ValueError("window is not raw int16")
            dims = [int(x) for x in t[f"TDIM{n}"].strip("() ").split(",")]
            col = (n, off, rep, dims)
        off += rep * size[m.group(2)]
    if off != naxis1 or col is None or col[3][0] * col[3][1] != col[2]:
        raise ValueError("column layout")
    end = pos + naxis1 * naxis2
    if len(buf) != end + (-end) % 2880 or buf[end:].count(0) != len(buf) - end:
        raise ValueError("table length or padding")
    n, coff, rep, dims = col
    vals: list[int] = []
    fmt = f">{rep}h"
    for r in range(naxis2):
        s = pos + r * naxis1 + coff
        vals.extend(struct.unpack_from(fmt, buf, s))
    meta = {"ttype": t[f"TTYPE{n}"].strip(), "shape": [naxis2, dims[1], dims[0]], "stud_acr": p.get("STUD_ACR", "").strip(),
            "date_obs": p.get("DATE_OBS", "")}
    return meta, vals, struct.pack(f"<{len(vals)}h", *vals)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    data, recipe = Path(args.data_dir), Path(args.recipe_dir)
    pins = list(csv.DictReader(open(recipe / "sources.tsv", newline=""), delimiter="\t"))
    index = [json.loads(line) for line in open(data / "index" / DATASET_ID / "samples.jsonl")]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    for r in index:
        for f in INDEX_FIELDS:
            if f not in r:
                raise SystemExit(f"index row lacks {f}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "int", 16, "little", 2):
            raise SystemExit(f"bad index typing {r['sample_path']}")
        if r["sample_size_bytes"] != 2 * r["value_count"]:
            raise SystemExit(f"size/value mismatch {r['sample_path']}")

    kept, dropped, years, studies, digests = 0, 0, set(), set(), set()
    seen_paths = set()
    for i, pin in enumerate(pins, 1):
        src = data / "downloads" / DATASET_ID / "fits" / pin["filename"]
        raw = src.read_bytes()
        if len(raw) != int(pin["size_bytes"]) or base64.b64encode(hashlib.sha1(raw).digest()).decode() != pin["sha1_b64"]:
            raise SystemExit(f"download pin mismatch {pin['filename']}")
        meta, vals, le = decode(src)
        if meta["ttype"] != pin["ttype"] or meta["stud_acr"] != pin["stud_acr"]:
            raise SystemExit(f"header drift {pin['filename']}")
        lo, hi = min(vals), max(vals)
        if lo < 0 or hi > 16383:
            raise SystemExit(f"value range {lo}..{hi} {pin['filename']}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{pin['filename'][:-8]}.i16"
        if lo == 0:
            if rel in by_path or (data / rel).exists():
                raise SystemExit(f"{pin['filename']} has zero (dropout) values but was emitted")
            dropped += 1
            continue
        if rel not in by_path:
            raise SystemExit(f"missing sample for {pin['filename']}")
        med = statistics.median_low(vals)
        if med < 400 or len(set(vals)) < 64 or hi <= med:
            raise SystemExit(f"degenerate sample {pin['filename']}")
        got = (data / rel).read_bytes()
        if got != le:
            raise SystemExit(f"byte mismatch {rel}")
        row = by_path[rel]
        if row["value_count"] != len(vals) or row["sample_size_bytes"] != len(got) or row.get("shape") != meta["shape"]:
            raise SystemExit(f"index mismatch {rel}")
        d = hashlib.sha256(got).hexdigest()
        if d in digests:
            raise SystemExit(f"duplicate sample content {rel}")
        digests.add(d)
        seen_paths.add(rel)
        kept += 1
        years.add(meta["date_obs"][:4])
        studies.add(meta["stud_acr"])
        if i % 10 == 0:
            print(f"verified {i}/{len(pins)} kept={kept} dropped={dropped}", flush=True)
    if seen_paths != set(by_path):
        raise SystemExit("index lists samples that are not derived from pinned files")
    on_disk = {str(p.relative_to(data)) for p in (data / "samples" / DATASET_ID / SERIES_ID).iterdir()}
    if on_disk != seen_paths:
        raise SystemExit("unexpected files in the sample directory")
    total = sum(r["sample_size_bytes"] for r in index)
    med_vals = statistics.median_low([r["value_count"] for r in index])
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != kept or series["total_size_bytes"] != total:
        raise SystemExit(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {kept}/{total}")
    if kept < MIN_SAMPLES or len(years) < MIN_YEARS or len(studies) < MIN_STUDIES or med_vals < 1000 or total > 1_000_000_000:
        raise SystemExit(f"scope below claim: samples={kept} years={len(years)} studies={len(studies)} median_values={med_vals}")
    print(f"verify ok samples={kept} dropped={dropped} bytes={total} years={len(years)} studies={len(studies)} median_values={med_vals}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
