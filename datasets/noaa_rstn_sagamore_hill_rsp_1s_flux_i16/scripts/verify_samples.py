#!/usr/bin/env python3
"""Independent verifier for noaa_rstn_sagamore_hill_rsp_1s_flux_i16.

Shares no code with rsp.py. It re-reads every pinned day file with a
streaming zlib decoder, assigns whitespace tokens to frequency columns by
their right-edge character position (each field is right-aligned in a
7-character slot ending at column 18 + 7*(k+1)), and re-derives the 8800 and
15400 MHz int16 samples and their int32 time series. Every sample is
compared byte for byte, index fields and manifest totals are checked, the
channel-day exclusion rule is re-applied, and degenerate samples (constant,
too few values, saturated) are rejected.
"""
from __future__ import annotations

import argparse
import array
import collections
import datetime as dt
import hashlib
import json
import re
import sys
import tomllib
import zlib
from pathlib import Path

DATASET_ID = "noaa_rstn_sagamore_hill_rsp_1s_flux_i16"
COLUMN_OF_RIGHT_EDGE = {18 + 7 * (k + 1): k for k in range(8)}
WANTED = {8800: 6, 15400: 7}
FLUX = {8800: "rsp_8800mhz_flux_sfu_i16", 15400: "rsp_15400mhz_flux_sfu_i16"}
TIME = {8800: "rsp_8800mhz_time_utc_s_i32", 15400: "rsp_15400mhz_time_utc_s_i32"}
MIN_VALUES = 1000
MIN_DISTINCT = 16
TOKEN = re.compile(rb"\S+")
INT = re.compile(rb"-?[0-9]+")
STAMP = re.compile(rb"K7OL(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})")
MON = {m: i + 1 for i, m in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split())}

errors: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR: {msg}")


def stream_lines(path: Path):
    """Yield decompressed lines (without CRLF) using a streaming zlib decoder."""
    d = zlib.decompressobj(31)
    buf = b""
    crc = 0
    total = 0
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1 << 16)
            if not chunk:
                break
            data = d.decompress(chunk)
            crc = zlib.crc32(data, crc)
            total += len(data)
            buf += data
            *done, buf = buf.split(b"\n")
            for line in done:
                yield line
        data = d.flush()
        crc = zlib.crc32(data, crc)
        total += len(data)
        buf += data
    if not d.eof:
        raise ValueError(f"{path.name}: truncated gzip stream")
    if buf:
        raise ValueError(f"{path.name}: last line lacks a line feed")
    yield (crc, total)


def derive(path: Path, day: dt.date):
    out = {f: (array.array("h"), array.array("i")) for f in WANTED}
    raw_out = {f: [] for f in WANTED}
    blanks = {f: 0 for f in WANTED}
    nlines = 0
    trailer = None
    for item in stream_lines(path):
        if isinstance(item, tuple):
            trailer = item
            break
        nlines += 1
        if not item.endswith(b"\r"):
            raise ValueError(f"{path.name} line {nlines}: no CRLF")
        line = item[:-1]
        if len(line) != 74:
            raise ValueError(f"{path.name} line {nlines}: length {len(line)}")
        toks = [(m.group(), m.end()) for m in TOKEN.finditer(line)]
        sm = STAMP.fullmatch(toks[0][0])
        if not sm or toks[0][1] != 18:
            raise ValueError(f"{path.name} line {nlines}: bad station/timestamp token {toks[0][0]!r}")
        y, mo, dd, hh, mi, ss = (int(g) for g in sm.groups())
        off = (dt.date(y, mo, dd) - day).days
        if off not in (-1, 0, 1) or hh > 23 or mi > 59 or ss > 59:
            raise ValueError(f"{path.name} line {nlines}: timestamp out of range {toks[0][0]!r}")
        secs = off * 86400 + hh * 3600 + mi * 60 + ss
        cols: dict[int, int] = {}
        for tok, end in toks[1:]:
            k = COLUMN_OF_RIGHT_EDGE.get(end)
            if k is None or not INT.fullmatch(tok) or len(tok) > 7 or k in cols:
                raise ValueError(f"{path.name} line {nlines}: token {tok!r} ends at {end}, not a field edge")
            cols[k] = int(tok)
        for f, k in WANTED.items():
            if k in cols:
                raw_out[f].append(cols[k])
                out[f][1].append(secs)
            else:
                blanks[f] += 1
    return out, raw_out, blanks, nlines, trailer


def status_of(vals: list[int]) -> str:
    if len(vals) < MIN_VALUES:
        return "too_few_values"
    if min(vals) < -32768 or max(vals) > 32767:
        return "outside_int16"
    if len(set(vals)) < MIN_DISTINCT:
        return "degenerate"
    return "ok"


def main() -> None:
    ap = argparse.ArgumentParser()
    for a in ("--manifest", "--sources", "--downloads", "--index", "--data-root"):
        ap.add_argument(a, required=True)
    args = ap.parse_args()
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    src_lines = Path(args.sources).read_text(encoding="utf-8").splitlines()
    head = src_lines[0].split("\t")
    sources = [dict(zip(head, l.split("\t"))) for l in src_lines[1:] if l.strip()]

    excl_path = Path(args.sources).with_name("sources_excluded.tsv")
    excluded_names = {l.split("\t")[0] for l in excl_path.read_text(encoding="utf-8").splitlines()[1:] if l.strip()}
    if len(excluded_names) != 5:
        fail(f"{excl_path.name}: expected the 5 pinned upstream-defective files, found {len(excluded_names)}")
    names = [s["filename"] for s in sources]
    if len(set(names)) != len(names) or len({s["date"] for s in sources}) != len(sources):
        fail("sources.tsv has duplicate files or dates")
    if excluded_names & set(names):
        fail(f"defective files present in sources.tsv: {sorted(excluded_names & set(names))}")

    index = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    by_path = {}
    for r in index:
        if r["sample_path"] in by_path:
            fail(f"duplicate index path {r['sample_path']}")
        by_path[r["sample_path"]] = r
    if [r["sample_path"] for r in index] != sorted(by_path):
        fail("index rows not sorted by sample_path")

    seen = set()
    excluded = []
    dropped_total = {f: 0 for f in WANTED}
    for n, s in enumerate(sources, 1):
        name = s["filename"]
        m = re.fullmatch(r"(\d{2})([a-z]{3})(\d{2})\.k7o\.gz", name, re.IGNORECASE)
        day = dt.date.fromisoformat(s["date"])
        if not m or dt.date(2000 + int(m.group(3)), MON[m.group(2).lower()], int(m.group(1))) != day:
            fail(f"{name}: name/date mismatch")
            continue
        if not (dt.date(2013, 1, 1) <= day <= dt.date(2015, 5, 31)):
            fail(f"{name}: outside 2013-01-01..2015-05-31")
        gz = downloads / name
        if not gz.is_file() or gz.stat().st_size != int(s["size_bytes"]):
            fail(f"{name}: missing or wrong size")
            continue
        if s["sha256"] not in ("", "-"):
            if hashlib.sha256(gz.read_bytes()).hexdigest() != s["sha256"]:
                fail(f"{name}: sha256 mismatch")
                continue
        try:
            out, raw_out, blanks, nlines, (crc, total) = derive(gz, day)
        except (ValueError, zlib.error) as exc:
            fail(str(exc))
            continue
        if f"{crc:08x}" != s["gzip_crc32"] or total != int(s["gzip_isize"]) or nlines != int(s["lines"]):
            fail(f"{name}: crc/isize/lines {crc:08x}/{total}/{nlines} != pinned")
        stem = f"sagamore_hill_{day:%Y%m%d}"
        for f in WANTED:
            vals = raw_out[f]
            st = status_of(vals)
            fp = f"samples/{DATASET_ID}/{FLUX[f]}/{stem}_{f}mhz.i16"
            tp = f"samples/{DATASET_ID}/{TIME[f]}/{stem}_{f}mhz_time.i32"
            if st != "ok":
                excluded.append((s["date"], f, st))
                if fp in by_path or tp in by_path:
                    fail(f"{fp}: channel-day should be excluded ({st}) but is indexed")
                continue
            flux, times = out[f]
            flux.extend(vals)
            if sys.byteorder != "little":
                flux.byteswap()
                times.byteswap()
            for path, arr, sid, kind, width, role in ((fp, flux, FLUX[f], "int", 16, "primary"),
                                                      (tp, times, TIME[f], "int", 32, "auxiliary")):
                seen.add(path)
                r = by_path.get(path)
                if r is None:
                    fail(f"{path}: missing from index")
                    continue
                expected = arr.tobytes()
                disk = data_root / path
                if not disk.is_file() or disk.read_bytes() != expected:
                    fail(f"{path}: bytes differ from independent re-derivation")
                want = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": kind, "bit_width": width,
                        "endianness": "little", "element_size_bytes": width // 8,
                        "sample_size_bytes": len(expected), "value_count": len(arr), "role": role,
                        "dropped_blank_rows": blanks[f]}
                for k, v in want.items():
                    if r.get(k) != v:
                        fail(f"{path}: index {k}={r.get(k)!r} != {v!r}")
                vlist = arr.tolist() if sys.byteorder == "little" else None
                if vlist is not None and (r.get("min") != min(vlist) or r.get("max") != max(vlist)):
                    fail(f"{path}: index min/max mismatch")
            dropped_total[f] += blanks[f]
            # degeneracy of the primary sample
            vals_set = set(vals)
            if len(vals_set) < MIN_DISTINCT:
                fail(f"{fp}: degenerate")
            top = max(collections.Counter(vals).values())
            if top / len(vals) > 0.9:
                fail(f"{fp}: one value covers {top / len(vals):.1%} of the sample")
        if n % 100 == 0:
            print(f"verified {n}/{len(sources)} days")

    extra = set(by_path) - seen
    if extra:
        fail(f"{len(extra)} index rows not re-derived, e.g. {sorted(extra)[:3]}")

    # manifest totals and floors
    for ser in manifest["series"]:
        rows = [r for r in index if r["series_id"] == ser["id"]]
        if ser["sample_count"] != len(rows):
            fail(f"manifest {ser['id']} sample_count {ser['sample_count']} != {len(rows)}")
        tot = sum(r["sample_size_bytes"] for r in rows)
        if ser["total_size_bytes"] != tot:
            fail(f"manifest {ser['id']} total_size_bytes {ser['total_size_bytes']} != {tot}")
        if ser.get("role") == "primary":
            counts = sorted(r["value_count"] for r in rows)
            med = (counts[len(counts) // 2] + counts[(len(counts) - 1) // 2]) / 2 if counts else 0
            print(f"{ser['id']}: samples={len(rows)} bytes={tot} values={sum(counts)} median={med}")
            if med < 1000 or (sum(counts) < 10000 and tot < 100_000):
                fail(f"{ser['id']}: below acceptance floor")
    prim = sum(r["sample_size_bytes"] for r in index if r["role"] == "primary")
    if prim > 1_000_000_000:
        fail(f"primary bytes {prim} exceed 1 GB")
    print(f"excluded channel-days ({len(excluded)}): {excluded}")
    print(f"dropped blank rows: {dropped_total}")
    if errors:
        print(f"VERIFY FAILED: {len(errors)} errors")
        raise SystemExit(1)
    print(f"VERIFY OK: {len(sources)} days, {len(index)} index rows")


if __name__ == "__main__":
    main()
