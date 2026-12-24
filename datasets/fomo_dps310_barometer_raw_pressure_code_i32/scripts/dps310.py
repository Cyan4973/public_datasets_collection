#!/usr/bin/env python3
"""FoMo DPS310 barometer raw pressure code (int32) helper.

Subcommands:
  selftest   validate both CSV parsers, the S3 ETag computation, the
             degeneracy/config screen and the int32 writer on synthetic
             inputs (run by download, build and verify)
  check      download helper: one file's pinned size + S3 ETag (MD5 or
             8 MiB multipart MD5), exact 16-column header, and the first
             rows carry the pinned DPS310 config and a 24-bit raw code
  build      stream every pinned dps310.csv with the csv module and emit
             raw_pressure of each trajectory as one little-endian int32
             sample, plus index and ingest stats
  verify     independently re-parse every CSV (manual byte splitting,
             struct packing; no csv module), re-derive exclusions, and
             check sample bytes, index, stats, floors and manifest totals

Pure standard library; no network access (download.sh does all transfers).
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import hashlib
import json
import math
import os
from pathlib import Path
import re
import statistics
import struct
import sys
import tomllib

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))
import dps310_pins as pins  # noqa: E402

DATASET_ID = "fomo_dps310_barometer_raw_pressure_code_i32"
SERIES_ID = "dps310_raw_pressure_code_i32"
HEADER = ["timestamp", "c0", "c1", "c00", "c01", "c10", "c11", "c20", "c21", "c30",
          "raw_pressure", "raw_temperature", "scale_pressure", "scale_temperature",
          "pressure", "temperature"]
N_FIELDS = len(HEADER)
HEADER_BYTES = ",".join(HEADER).encode("ascii")
COEFFS = (220, -293, 78668, -2565, -47847, 1250, -7393, 67, -852)  # c0 c1 c00 c01 c10 c11 c20 c21 c30
COEFF_STR = [str(c) for c in COEFFS]
COEFF_BYTES = [s.encode("ascii") for s in COEFF_STR]
KP = 1040384   # DPS310 compensation scale factor for 64x oversampling
KT = 1040384
KP_STR, KT_STR = str(KP), str(KT)
I_TS, I_RP, I_RT, I_SP, I_ST, I_P = 0, 10, 11, 12, 13, 14
CODE_MIN, CODE_MAX = -(1 << 23), (1 << 23) - 1   # 24-bit two's complement
INT_RE = re.compile(r"^-?[0-9]+$")
INT_RE_B = re.compile(rb"^-?[0-9]+$")

# Screen (shared by build and verify).
MIN_VALUES = 1000
MAX_MODE_SHARE = 0.80
POLY_EXACT_TOL_PA = 1e-6     # |published pressure - datasheet polynomial(raw row)|
MIN_POLY_EXACT_FRACTION = 0.95
MAX_POLY_DEV_PA = 25.0       # neighbour-row logging race stays well below this
MAX_EXCLUDED = 8             # more exclusions than this = something is wrong


def poly_pa(rp: int, rt: int) -> float:
    """DPS310 datasheet compensated pressure (Pa) from raw codes and the pinned coefficients."""
    c0, c1, c00, c01, c10, c11, c20, c21, c30 = COEFFS
    p = rp / KP
    t = rt / KT
    return c00 + p * (c10 + p * (c20 + p * c30)) + t * c01 + t * p * (c11 + p * c21)


def s3_etag(path: Path, chunk: int = pins.MULTIPART_CHUNK, multipart: bool | None = None) -> str:
    """S3 ETag of a local file: MD5, or md5(concat part md5s)-n for multipart uploads."""
    digests = []
    whole = hashlib.md5()
    with path.open("rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            whole.update(block)
            digests.append(hashlib.md5(block).digest())
    if multipart is None:
        multipart = len(digests) > 1
    if not multipart:
        return whole.hexdigest()
    return hashlib.md5(b"".join(digests)).hexdigest() + f"-{len(digests)}"


def etag_matches(path: Path, etag: str) -> bool:
    return s3_etag(path, multipart=("-" in etag)) == etag


def sample_name(key: str) -> tuple[str, str, str]:
    parts = key.split("/")
    if len(parts) != 5 or parts[0] != "data" or parts[3:] != ["metadata", "dps310.csv"]:
        raise SystemExit(f"unexpected key layout: {key}")
    return parts[1], parts[2], f"{parts[1]}__{parts[2]}"


def local_path(download_dir: Path, key: str) -> Path:
    dep, traj, _ = sample_name(key)
    return download_dir / dep / traj / "dps310.csv"


# --------------------------------------------------------------------------
# build-side parser (csv module)
# --------------------------------------------------------------------------

def parse_build(path: Path) -> dict:
    """Return {'header_ok', 'values': array('i'), 'config_bad', 'poly_exact', 'poly_max_dev', 'ts_nonincreasing', 'ts_first', 'ts_last'}."""
    out = array.array("i")
    res = {"header_ok": True, "values": out, "config_bad": 0, "first_config_bad_line": None,
           "poly_exact": 0, "poly_max_dev": 0.0, "ts_nonincreasing": 0, "ts_first": None, "ts_last": None}
    with path.open("r", encoding="ascii", newline="") as handle:
        reader = csv.reader(handle)
        header = next(reader)
        if header != HEADER:
            res["header_ok"] = False
            return res
        prev_ts = None
        for lineno, row in enumerate(reader, start=2):
            if len(row) != N_FIELDS:
                raise ValueError(f"{path} line {lineno}: {len(row)} fields")
            if row[1:10] != COEFF_STR or row[I_SP] != KP_STR or row[I_ST] != KT_STR:
                res["config_bad"] += 1
                if res["first_config_bad_line"] is None:
                    res["first_config_bad_line"] = lineno
            cell, tcell, tscell = row[I_RP], row[I_RT], row[I_TS]
            if not (INT_RE.fullmatch(cell) and INT_RE.fullmatch(tcell) and INT_RE.fullmatch(tscell)):
                raise ValueError(f"{path} line {lineno}: non-integer raw_pressure/raw_temperature/timestamp")
            v = int(cell)
            t = int(tcell)
            if not (CODE_MIN <= v <= CODE_MAX and CODE_MIN <= t <= CODE_MAX):
                raise ValueError(f"{path} line {lineno}: raw code outside 24-bit two's complement")
            ts = int(tscell)
            if prev_ts is None:
                res["ts_first"] = ts
            elif ts <= prev_ts:
                res["ts_nonincreasing"] += 1
            prev_ts = ts
            dev = abs(float(row[I_P]) - poly_pa(v, t))
            if not math.isfinite(dev):
                raise ValueError(f"{path} line {lineno}: non-finite pressure")
            if dev <= POLY_EXACT_TOL_PA:
                res["poly_exact"] += 1
            if dev > res["poly_max_dev"]:
                res["poly_max_dev"] = dev
            out.append(v)
        res["ts_last"] = prev_ts
    return res


# --------------------------------------------------------------------------
# verify-side parser (manual byte splitting, struct packing)
# --------------------------------------------------------------------------

def parse_verify(path: Path) -> dict:
    vals: list[int] = []
    res = {"header_ok": True, "config_bad": 0, "poly_exact": 0, "poly_max_dev": 0.0,
           "ts_nonincreasing": 0, "ts_first": None, "ts_last": None}
    c0, c1, c00, c01, c10, c11, c20, c21, c30 = COEFFS
    with path.open("rb") as handle:
        first = handle.readline()
        if not first.endswith(b"\n") or first[:-1].rstrip(b"\r") != HEADER_BYTES:
            res["header_ok"] = False
            res["packed"] = b""
            return res
        lineno = 1
        prev_ts = None
        for raw in handle:
            lineno += 1
            line = raw[:-1] if raw.endswith(b"\n") else raw
            line = line[:-1] if line.endswith(b"\r") else line
            if not line:
                raise ValueError(f"{path} line {lineno}: blank line")
            parts = line.split(b",")
            if len(parts) != N_FIELDS:
                raise ValueError(f"{path} line {lineno}: {len(parts)} fields")
            if parts[1:10] != COEFF_BYTES or parts[I_SP] != b"%d" % KP or parts[I_ST] != b"%d" % KT:
                res["config_bad"] += 1
            if not (INT_RE_B.fullmatch(parts[I_RP]) and INT_RE_B.fullmatch(parts[I_RT])
                    and INT_RE_B.fullmatch(parts[I_TS])):
                raise ValueError(f"{path} line {lineno}: non-integer raw code/timestamp")
            v = int(parts[I_RP])
            t = int(parts[I_RT])
            if v < CODE_MIN or v > CODE_MAX or t < CODE_MIN or t > CODE_MAX:
                raise ValueError(f"{path} line {lineno}: raw code outside 24-bit range")
            ts = int(parts[I_TS])
            if prev_ts is None:
                res["ts_first"] = ts
            elif ts <= prev_ts:
                res["ts_nonincreasing"] += 1
            prev_ts = ts
            # Same datasheet polynomial written out independently (Horner form kept so
            # floating-point rounding is identical to the publisher's computation).
            ps = v / KP
            tsc = t / KT
            comp = c00 + ps * (c10 + ps * (c20 + ps * c30)) + tsc * c01 + tsc * ps * (c11 + ps * c21)
            dev = abs(float(parts[I_P]) - comp)
            if dev <= POLY_EXACT_TOL_PA:
                res["poly_exact"] += 1
            if dev > res["poly_max_dev"]:
                res["poly_max_dev"] = dev
            vals.append(v)
        res["ts_last"] = prev_ts
    res["packed"] = struct.pack(f"<{len(vals)}i", *vals)
    res["n"] = len(vals)
    return res


# --------------------------------------------------------------------------
# shared statistics and screen
# --------------------------------------------------------------------------

def series_stats(vals) -> dict:
    n = len(vals)
    if n == 0:
        return {"value_count": 0}
    counts = collections.Counter(vals)
    mode_value, mode_count = counts.most_common(1)[0]
    runs = 1
    steps = []
    prev = vals[0]
    for v in vals[1:]:
        if v != prev:
            runs += 1
            steps.append(abs(v - prev))
            prev = v
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct": len(counts),
        "mode_value": mode_value,
        "mode_share": round(mode_count / n, 6),
        "hold_runs": runs,
        "repeat_fraction": round((n - runs) / max(1, n - 1), 6),
        "mean_hold_run": round(n / runs, 4),
        "median_abs_step": statistics.median(steps) if steps else 0,
        "max_abs_step": max(steps) if steps else 0,
    }


def exclusion_reason(parsed: dict, st: dict) -> str | None:
    if not parsed["header_ok"]:
        return "header differs from the pinned 16-column header"
    if parsed["config_bad"]:
        return f"{parsed['config_bad']} rows with coefficients/scale factors different from the pinned DPS310 config"
    n = st["value_count"]
    if n < MIN_VALUES:
        return f"only {n} rows"
    if st["mode_share"] >= MAX_MODE_SHARE:
        return f"one value on {st['mode_share']:.3f} of rows"
    frac = parsed["poly_exact"] / n
    if frac < MIN_POLY_EXACT_FRACTION:
        return f"published pressure matches the datasheet polynomial on only {frac:.4f} of rows"
    if parsed["poly_max_dev"] > MAX_POLY_DEV_PA:
        return f"published pressure deviates by up to {parsed['poly_max_dev']:.3f} Pa from the polynomial"
    return None


def le_bytes(values: array.array) -> bytes:
    out = array.array("i", values)
    if out.itemsize != 4:
        raise SystemExit("array('i') is not 32-bit on this platform")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def check_pins() -> None:
    if len(pins.OBJECTS) != pins.EXPECTED_OBJECTS or len({o[0] for o in pins.OBJECTS}) != pins.EXPECTED_OBJECTS:
        raise SystemExit("pinned object count changed")
    if sum(o[1] for o in pins.OBJECTS) != pins.EXPECTED_TOTAL_BYTES:
        raise SystemExit("pinned total bytes changed")
    if len(pins.OBJECTS) + len(pins.MISSING_TRAJECTORIES) != pins.TOTAL_TRAJECTORIES:
        raise SystemExit("pinned + missing trajectories != 60")
    for key, size, etag, _ in pins.OBJECTS:
        sample_name(key)
        if "-" in etag:
            if int(etag.split("-")[1]) != math.ceil(size / pins.MULTIPART_CHUNK):
                raise SystemExit(f"multipart count inconsistent with 8 MiB parts: {key}")
        elif not re.fullmatch(r"[0-9a-f]{32}", etag):
            raise SystemExit(f"bad etag {etag}")


def check_license(download_dir: Path) -> None:
    lic = download_dir / "LICENSE.txt"
    data = lic.read_bytes()
    if len(data) != pins.LICENSE_SIZE or sha256_bytes(data) != pins.LICENSE_SHA256 \
            or pins.LICENSE_SENTENCE.encode() not in data:
        raise SystemExit("LICENSE.txt missing or changed")


# --------------------------------------------------------------------------
# selftest
# --------------------------------------------------------------------------

def _synthetic_rows(n: int, start: int = -360000) -> tuple[list[str], list[int]]:
    rows, vals = [], []
    v, t = start, 380000
    for i in range(n):
        if i % 20 == 0:
            v += ((i * 7919) % 41) - 20
        if i % 7 == 0:
            t += ((i * 104729) % 11) - 5
        vals.append(v)
        p = poly_pa(v, t)
        cells = [str(1732203883437650 + 10000 * i)] + COEFF_STR + [str(v), str(t), KP_STR, KT_STR,
                                                                   repr(p), repr(0.5 * 220 - 293 * t / KT)]
        rows.append(",".join(cells))
    return rows, vals


def cmd_selftest(_args) -> int:
    import tempfile
    check_pins()
    n = 5000
    rows, vals = _synthetic_rows(n)
    # one neighbour-row race row (pressure from the next raw code): allowed
    r = rows[100].split(",")
    r[I_P] = repr(poly_pa(vals[100] + 3, int(r[I_RT])))
    rows[100] = ",".join(r)
    text = ",".join(HEADER) + "\n" + "\n".join(rows) + "\n"
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / "dps310.csv"
        p.write_bytes(text.encode("ascii"))
        a = parse_build(p)
        b = parse_verify(p)
        if list(a["values"]) != vals or le_bytes(a["values"]) != b["packed"] \
                or b["packed"] != struct.pack(f"<{n}i", *vals):
            raise SystemExit("selftest: parsers disagree with synthetic truth")
        if struct.unpack_from("<i", b["packed"], 0)[0] != vals[0] or b["packed"][3] != 0xFF:
            raise SystemExit("selftest: little-endian packing wrong")
        for k in ("config_bad", "poly_exact", "ts_nonincreasing", "ts_first", "ts_last"):
            if a[k] != b[k]:
                raise SystemExit(f"selftest: parsers disagree on {k}")
        if a["poly_exact"] != n - 1 or a["poly_max_dev"] <= 0:
            raise SystemExit(f"selftest: polynomial check wrong {a['poly_exact']}")
        st = series_stats(a["values"])
        if exclusion_reason(a, st) is not None:
            raise SystemExit(f"selftest: healthy synthetic excluded: {exclusion_reason(a, st)}")
        if abs(st["mean_hold_run"] - 20) > 1:
            raise SystemExit(f"selftest: hold-run stat wrong {st['mean_hold_run']}")
        # CRLF variant parses identically
        p.write_bytes(text.replace("\n", "\r\n").encode("ascii"))
        if parse_verify(p)["packed"] != b["packed"] or list(parse_build(p)["values"]) != vals:
            raise SystemExit("selftest: CRLF variant differs")
        # screen cases
        bad_cfg = list(rows)
        bad_cfg[50] = bad_cfg[50].replace(",78668,", ",78669,", 1)
        p.write_bytes((",".join(HEADER) + "\n" + "\n".join(bad_cfg) + "\n").encode())
        for fn in (parse_build, parse_verify):
            res = fn(p)
            if res["config_bad"] != 1:
                raise SystemExit(f"selftest: {fn.__name__} missed config change")
        ra = parse_build(p)
        if exclusion_reason(ra, series_stats(ra["values"])) is None:
            raise SystemExit("selftest: config change not excluded")
        p.write_bytes(text.replace("raw_pressure", "raw_press", 1).encode())
        for fn in (parse_build, parse_verify):
            if fn(p)["header_ok"]:
                raise SystemExit(f"selftest: {fn.__name__} accepted wrong header")
        crows, _ = _synthetic_rows(2000)
        const = [",".join(r.split(",")[:I_RP] + ["-350000", "380000"] + r.split(",")[I_SP:I_P]
                          + [repr(poly_pa(-350000, 380000)), "3.0"]) for r in crows]
        p.write_bytes((",".join(HEADER) + "\n" + "\n".join(const) + "\n").encode())
        rc = parse_build(p)
        if "one value" not in (exclusion_reason(rc, series_stats(rc["values"])) or ""):
            raise SystemExit("selftest: constant series not excluded")
        short = (",".join(HEADER) + "\n" + "\n".join(rows[:500]) + "\n").encode()
        p.write_bytes(short)
        rs = parse_build(p)
        if "only" not in (exclusion_reason(rs, series_stats(rs["values"])) or ""):
            raise SystemExit("selftest: short file not excluded")
        # defects fatal in both parsers
        def mutate(field: int, value: str) -> str:
            r = rows[10].split(",")
            r[field] = value
            return ",".join(r)
        bad_cases = {"empty": mutate(I_RP, ""), "float": mutate(I_RP, "-350000.5"),
                     "range": mutate(I_RP, str(1 << 23)), "fields": rows[10] + ",9",
                     "temp": mutate(I_RT, "x")}
        for name, bad in bad_cases.items():
            rr = list(rows)
            rr[10] = bad
            p.write_bytes((",".join(HEADER) + "\n" + "\n".join(rr) + "\n").encode("ascii"))
            for fn in (parse_build, parse_verify):
                try:
                    fn(p)
                except ValueError:
                    continue
                raise SystemExit(f"selftest: {fn.__name__} accepted defect {name}")
        # S3 ETag: single part and multipart with a small chunk
        blob = os.urandom(10000)
        q = Path(tmp) / "blob"
        q.write_bytes(blob)
        if s3_etag(q) != hashlib.md5(blob).hexdigest():
            raise SystemExit("selftest: single-part etag wrong")
        parts = [blob[i:i + 4096] for i in range(0, len(blob), 4096)]
        want = hashlib.md5(b"".join(hashlib.md5(x).digest() for x in parts)).hexdigest() + "-3"
        if s3_etag(q, chunk=4096) != want:
            raise SystemExit("selftest: multipart etag wrong")
    # datasheet polynomial against a published FoMo row
    if abs(poly_pa(-353564, 379189) - 93021.06069333236) > 1e-9:
        raise SystemExit("selftest: datasheet polynomial differs from published row")
    print("selftest ok")
    return 0


# --------------------------------------------------------------------------
# download helper
# --------------------------------------------------------------------------

def cmd_check(args) -> int:
    path, size, etag = Path(args.path), int(args.size), args.etag
    if path.stat().st_size != size:
        raise SystemExit(f"{args.key}: size {path.stat().st_size} != pinned {size}")
    if not etag_matches(path, etag):
        raise SystemExit(f"{args.key}: S3 ETag mismatch (object changed upstream?)")
    with path.open("rb") as handle:
        if handle.readline().rstrip(b"\r\n") != HEADER_BYTES:
            raise SystemExit(f"{args.key}: header differs from the pinned 16-column header")
        for _ in range(2000):
            line = handle.readline()
            if not line:
                break
            parts = line.rstrip(b"\r\n").split(b",")
            if len(parts) != N_FIELDS or parts[1:10] != COEFF_BYTES or parts[I_SP] != KP_STR.encode() \
                    or not INT_RE_B.fullmatch(parts[I_RP]) or not CODE_MIN <= int(parts[I_RP]) <= CODE_MAX:
                raise SystemExit(f"{args.key}: first rows do not carry the pinned DPS310 config / 24-bit raw code")
    print(f"check ok {args.key} bytes={size}")
    return 0


# --------------------------------------------------------------------------
# build
# --------------------------------------------------------------------------

def cmd_build(args) -> int:
    check_pins()
    ddir = Path(args.download_dir)
    data_root = Path(args.data_root)
    check_license(ddir)
    samples_dir = Path(args.samples_root) / SERIES_ID
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    samples_dir.mkdir(parents=True, exist_ok=True)
    for old in samples_dir.glob("*.bin"):
        old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows, files, excluded = [], [], []
    seen = {}
    for key, size, etag, _ in pins.OBJECTS:
        dep, traj, name = sample_name(key)
        path = local_path(ddir, key)
        if not path.is_file() or path.stat().st_size != size:
            raise SystemExit(f"missing or wrong-size local file for {key}; run download.sh")
        if not etag_matches(path, etag):
            raise SystemExit(f"ETag mismatch for local {key}")
        parsed = parse_build(path)
        st = series_stats(parsed["values"]) if parsed["header_ok"] else {"value_count": 0}
        reason = exclusion_reason(parsed, st)
        rec = {"key": key, "deployment": dep, "trajectory": traj, "size_bytes": size, "etag": etag,
               "config_bad_rows": parsed["config_bad"], "poly_exact_rows": parsed["poly_exact"],
               "poly_max_dev_pa": round(parsed["poly_max_dev"], 6),
               "ts_nonincreasing": parsed["ts_nonincreasing"],
               "duration_s": (round((parsed["ts_last"] - parsed["ts_first"]) / 1e6, 3)
                              if parsed["ts_first"] is not None else None),
               "stats": st, "excluded": reason}
        files.append(rec)
        if reason is not None:
            excluded.append({"key": key, "reason": reason})
            print(f"EXCLUDE {key}: {reason}")
            continue
        payload = le_bytes(parsed["values"])
        digest = sha256_bytes(payload)
        if digest in seen:
            raise SystemExit(f"duplicate payload: {key} == {seen[digest]}")
        seen[digest] = key
        out = samples_dir / f"{name}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(payload)
        tmp.replace(out)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload),
            "value_count": st["value_count"], "min": st["min"], "max": st["max"],
            "sha256": digest, "source_key": key, "deployment": dep, "trajectory": traj,
        })
        print(f"sample {name} values={st['value_count']} min={st['min']} max={st['max']} "
              f"distinct={st['distinct']} repeat={st['repeat_fraction']} mode_share={st['mode_share']} "
              f"poly_exact={parsed['poly_exact'] / st['value_count']:.4f} poly_max_dev={parsed['poly_max_dev']:.3f}")
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit(f"{len(excluded)} files excluded (> {MAX_EXCLUDED}); inspect before accepting")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    total_values = sum(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID,
        "pinned_objects": len(pins.OBJECTS), "missing_trajectories": pins.MISSING_TRAJECTORIES,
        "samples": len(index_rows), "excluded": excluded,
        "total_values": total_values, "total_bytes": 4 * total_values,
        "median_values": statistics.median(r["value_count"] for r in index_rows) if index_rows else 0,
        "files": files,
    }
    stats_path.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build ok samples={len(index_rows)} excluded={len(excluded)} values={total_values} "
          f"bytes={4 * total_values} missing_trajectories={len(pins.MISSING_TRAJECTORIES)}")
    return 0


# --------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------

def cmd_verify(args) -> int:
    check_pins()
    ddir = Path(args.download_dir)
    data_root = Path(args.data_root)
    check_license(ddir)
    samples_dir = Path(args.samples_root) / SERIES_ID
    index = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    by_key = {r["source_key"]: r for r in index}
    if len(by_key) != len(index):
        raise SystemExit("duplicate source_key in index")
    expected_files = set()
    excluded = []
    digests = set()
    total_values = 0
    for key, size, etag, _ in pins.OBJECTS:
        dep, traj, name = sample_name(key)
        path = local_path(ddir, key)
        if path.stat().st_size != size or not etag_matches(path, etag):
            raise SystemExit(f"local file differs from pin: {key}")
        res = parse_verify(path)
        if res["header_ok"]:
            vals = struct.unpack(f"<{res['n']}i", res["packed"])
            st = series_stats(vals)
        else:
            vals, st = (), {"value_count": 0}
        reason = exclusion_reason(res, st)
        if reason is not None:
            excluded.append({"key": key, "reason": reason})
            if key in by_key:
                raise SystemExit(f"{key} should be excluded ({reason}) but is indexed")
            continue
        row = by_key.get(key)
        if row is None:
            raise SystemExit(f"{key} passes the screen but is missing from the index")
        sample = data_root / row["sample_path"]
        if sample.parent != samples_dir or sample.name != f"{name}.bin":
            raise SystemExit(f"unexpected sample path {row['sample_path']}")
        data = sample.read_bytes()
        if data != res["packed"]:
            raise SystemExit(f"sample bytes differ from independent re-parse: {name}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(data),
                "value_count": len(vals), "min": min(vals), "max": max(vals),
                "sha256": sha256_bytes(data), "deployment": dep, "trajectory": traj}
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"index field {k} wrong for {name}: {row.get(k)} != {v}")
        if st["distinct"] < 2 or st["max"] == st["min"]:
            raise SystemExit(f"constant sample {name}")
        if not (CODE_MIN <= st["min"] and st["max"] <= CODE_MAX):
            raise SystemExit(f"sample {name} outside 24-bit range")
        digest = sha256_bytes(data)
        if digest in digests:
            raise SystemExit(f"duplicate sample payload {name}")
        digests.add(digest)
        expected_files.add(sample.name)
        total_values += len(vals)
        print(f"ok {name} values={len(vals)} repeat={st['repeat_fraction']} distinct={st['distinct']}")
    actual = {p.name for p in samples_dir.iterdir()}
    if actual != expected_files:
        raise SystemExit(f"sample dir mismatch: extra={sorted(actual - expected_files)} "
                         f"missing={sorted(expected_files - actual)}")
    if len(digests) != len(expected_files):
        raise SystemExit("duplicate sample payloads")
    if sorted(excluded, key=lambda e: e["key"]) != sorted(stats["excluded"], key=lambda e: e["key"]):
        raise SystemExit("exclusions differ between build and verify")
    if len(excluded) > MAX_EXCLUDED:
        raise SystemExit("too many exclusions")
    if stats["samples"] != len(index) or stats["total_values"] != total_values:
        raise SystemExit("ingest_stats totals differ")
    counts = [r["value_count"] for r in index]
    total_bytes = 4 * total_values
    if not (total_values >= 10_000 or total_bytes >= 100_000) or statistics.median(counts) < 1000:
        raise SystemExit("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary bytes exceed 1 GB cap")
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        raise SystemExit("manifest must declare the series exactly once")
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != total_bytes:
        raise SystemExit(f"manifest totals differ: realized samples={len(index)} bytes={total_bytes}")
    print(f"verify ok samples={len(index)} excluded={len(excluded)} values={total_values} bytes={total_bytes} "
          f"median_values={statistics.median(counts)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check")
    for a in ("path", "key", "size", "etag"):
        c.add_argument(a)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        for a in ("--download-dir", "--samples-root", "--index", "--stats", "--data-root"):
            p.add_argument(a, required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "check": cmd_check, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
