#!/usr/bin/env python3
"""Vaisala LD40 'SPF' raw .BSC backscatter files (ACTRIS Cloudnet, Lindenberg).

Pure standard library.  Subcommands:

  selftest                      synthetic-file parser self-test (both decoders)
  check-meta  --sources --meta  per-file Cloudnet raw-files API record vs pin
  check-file  --sources --filename --file
                                size + md5 + full structural decode of one file
  build       --sources --downloads --data-root --manifest
  verify      --sources --downloads --data-root --manifest

File layout (every pinned file is exactly 2,824,103 bytes = 361 lines of
7,821 bytes + CRLF):

  line 0     'DATE     TIME  ' + ' '.join(f'{10*g:05d}' for g in 0..1300) + ' '
  line 1..360 'DD.MM.YY HH:MM ' + 1301 x ('NNNNN' + ' ')

The 360 data rows carry the file's date and minute stamps that start at
12:00, end at 17:59 and advance by 0, 1 or 2 minutes per row.  The profile
cadence is nominally one minute; the instrument's minute-resolution stamps
jitter around the minute boundary, so a stamp occasionally repeats and a
neighbouring one is skipped (e.g. 14:20, 14:22, 14:22, 14:23).  With 360 rows
spanning 12:00..17:59 the repeats and skips balance exactly.  The number of
repeated stamps is recorded per sample (timestamp_repeats).  Each value is a
non-negative zero-padded 5-digit integer (native LD40 backscatter code); any
value above 65535 is fatal.

Emitted window: only range gates 0..762 (0..7,620 m) are emitted.  Gates
763..835 (7,630..8,350 m) hold a fixed-position, source-undocumented block of
instrument status words (about 20 slots with values 6k..51k, zeros elsewhere),
not backscatter; gates 836..1300 never exceed 36 (pure noise floor).  All 1301
fields are still parsed and validated, and the status block's always-zero
gates (STATUS_ZERO_GATES) must be exactly 0 in every row so a shifted layout
cannot pass silently.

Build decodes by fixed-width slicing of the bytes; verify decodes
independently by ASCII text splitlines + whitespace tokenisation + regex and
compares the result byte-for-byte with the emitted sample.
"""
from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import os
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "cloudnet_lindenberg_ld40_spf_backscatter_u16"
SERIES_ID = "lindenberg_ld40_spf_backscatter_u16"
SOURCES_SHA256 = "924e05f9755ef8fd79e2c852f0e7a138f926dbfe7f86859db4fe391181400d78"
INSTRUMENT_UUID = "a0dac4c9-69e7-4e3e-8387-2f4bc55330d2"
INSTRUMENT_PID = "https://hdl.handle.net/21.12132/3.a0dac4c969e74e3e"
N_GATES = 1301
N_ROWS = 360
LINE_LEN = 7821  # without CRLF
REC_LEN = LINE_LEN + 2
FILE_SIZE = REC_LEN * (N_ROWS + 1)  # 2,824,103
START_MINUTE = 12 * 60
END_MINUTE = START_MINUTE + N_ROWS - 1  # 17:59
HEADER = ("DATE     TIME  " + "".join(f"{10 * g:05d} " for g in range(N_GATES))).encode("ascii")
assert len(HEADER) == LINE_LEN and FILE_SIZE == 2824103
N_EMIT = 763  # gates 0..762 = 0..7,620 m
STATUS_FIRST, STATUS_LAST = 763, 835
STATUS_ZERO_GATES = tuple([*range(763, 767), *range(769, 779), 780, 781, 793, 794, *range(802, 836)])
MAX_MODE_SHARE = 0.90  # fatal one-value dominance (the zlsim fill flag is 0.80)
MIN_DISTINCT = 50
U16_LE = sys.byteorder == "little"


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


# ---------------------------------------------------------------- sources ---

def load_sources(path: Path, check_pin: bool = True) -> list[dict]:
    raw = path.read_bytes()
    if check_pin and hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        fail(f"{path} sha256 does not match the pin {SOURCES_SHA256}")
    lines = raw.decode("ascii").splitlines()
    if lines[0].split("\t") != ["slot", "date", "uuid", "filename", "size", "md5"]:
        fail("unexpected sources.tsv header")
    rows = []
    for line in lines[1:]:
        slot, date, uuid, filename, size, md5 = line.split("\t")
        if filename != f"SPF_{date.replace('-', '')}_1200.BSC" or int(size) != FILE_SIZE:
            fail(f"bad sources row {line!r}")
        rows.append({"slot": slot, "date": date, "uuid": uuid, "filename": filename, "size": int(size), "md5": md5})
    if len({r["filename"] for r in rows}) != len(rows):
        fail("duplicate filenames in sources.tsv")
    return rows


def find_row(rows: list[dict], filename: str) -> dict:
    for r in rows:
        if r["filename"] == filename:
            return r
    fail(f"{filename} is not pinned in sources.tsv")


def md5_bytes(raw: bytes) -> str:
    return hashlib.md5(raw).hexdigest()


# ---------------------------------------------------------------- decoders --

def expected_stamp(date: str, minute: int) -> str:
    y, m, d = date.split("-")
    return f"{d}.{m}.{y[2:]} {minute // 60:02d}:{minute % 60:02d}"


MAX_STEP = 2


def check_status_block(row: list[int], where: str) -> None:
    for g in STATUS_ZERO_GATES:
        if row[g] != 0:
            fail(f"{where}: status-block gate {g} is {row[g]}, expected 0 (layout shifted?)")


def decode_fixed(raw: bytes, date: str) -> tuple[array.array, int]:
    """Build decoder: fixed-width byte slicing.  Returns gates 0..N_EMIT-1."""
    if len(raw) != FILE_SIZE:
        fail(f"size {len(raw)} != {FILE_SIZE}")
    if raw[:LINE_LEN] != HEADER or raw[LINE_LEN:REC_LEN] != b"\r\n":
        fail("header line differs from the 1301-gate 0..13000 m lattice")
    out = array.array("H")
    day = expected_stamp(date, 0)[:9].encode("ascii")  # 'DD.MM.YY '
    prev = None
    repeats = 0
    for r in range(N_ROWS):
        base = REC_LEN * (r + 1)
        line = raw[base:base + REC_LEN]
        if line[LINE_LEN:] != b"\r\n":
            fail(f"row {r}: missing CRLF")
        stamp = line[:15]
        hh, mm = stamp[9:11], stamp[12:14]
        if (stamp[:9] != day or stamp[11:12] != b":" or stamp[14:15] != b" "
                or not hh.isdigit() or not mm.isdigit() or int(mm) > 59):
            fail(f"row {r}: timestamp {stamp!r} does not match {day!r}HH:MM")
        minute = int(hh) * 60 + int(mm)
        if prev is None:
            if minute != START_MINUTE:
                fail(f"row {r}: first timestamp {stamp!r} is not 12:00")
        else:
            step = minute - prev
            if not 0 <= step <= MAX_STEP:
                fail(f"row {r}: timestamp {stamp!r} steps {step} min from the previous row")
            repeats += step == 0
        prev = minute
        fields = line[15:LINE_LEN].split(b" ")
        if len(fields) != N_GATES + 1 or fields[-1] != b"":
            fail(f"row {r}: {len(fields) - 1} fields")
        vals = []
        for f in fields[:-1]:
            if len(f) != 5 or not f.isdigit():
                fail(f"row {r}: non-integer field {f!r}")
            v = int(f)
            if v > 65535:
                fail(f"row {r}: value {v} exceeds uint16")
            vals.append(v)
        check_status_block(vals, f"row {r}")
        out.extend(vals[:N_EMIT])
    if prev != END_MINUTE:
        fail(f"last timestamp is minute {prev}, expected 17:59")
    return out, repeats


_STAMP_RE = re.compile(r"(\d\d)\.(\d\d)\.(\d\d)")
_TIME_RE = re.compile(r"(\d\d):(\d\d)")
_VAL_RE = re.compile(r"[0-9]{5}")


def decode_tokens(raw: bytes, date: str) -> tuple[array.array, int]:
    """Verify decoder: text lines + whitespace tokens + regex.  Returns gates 0..N_EMIT-1."""
    text = raw.decode("ascii")
    lines = text.split("\r\n")
    if len(lines) != N_ROWS + 2 or lines[-1] != "":
        fail(f"{len(lines) - 1} CRLF lines")
    head = lines[0].split()
    if head[:2] != ["DATE", "TIME"] or [int(h) for h in head[2:]] != list(range(0, 13001, 10)):
        fail("header gate heights differ")
    y, m, d = (int(x) for x in date.split("-"))
    out = array.array("H")
    prev = None
    repeats = 0
    for i, line in enumerate(lines[1:-1]):
        tok = line.split()
        if len(tok) != N_GATES + 2:
            fail(f"line {i + 1}: {len(tok)} tokens")
        ms = _STAMP_RE.fullmatch(tok[0])
        mt = _TIME_RE.fullmatch(tok[1])
        if not ms or not mt:
            fail(f"line {i + 1}: bad stamp {tok[0]} {tok[1]}")
        if (int(ms.group(1)), int(ms.group(2)), 2000 + int(ms.group(3))) != (d, m, y):
            fail(f"line {i + 1}: date {tok[0]} != {date}")
        if int(mt.group(2)) > 59:
            fail(f"line {i + 1}: bad minute {tok[1]}")
        minute = int(mt.group(1)) * 60 + int(mt.group(2))
        if prev is None:
            if minute != START_MINUTE:
                fail(f"first profile at {tok[1]}, expected 12:00")
        elif not prev <= minute <= prev + MAX_STEP:
            fail(f"line {i + 1}: minute step {prev} -> {minute}")
        else:
            repeats += minute == prev
        prev = minute
        row = []
        for t in tok[2:]:
            if not _VAL_RE.fullmatch(t):
                fail(f"line {i + 1}: token {t!r}")
            v = int(t, 10)
            if not 0 <= v <= 65535:
                fail(f"line {i + 1}: value {v} out of uint16")
            row.append(v)
        if any(row[g] for g in STATUS_ZERO_GATES):
            fail(f"line {i + 1}: non-zero value in the status block's zero gates")
        out.extend(row[:N_EMIT])
    if len(out) != N_ROWS * N_EMIT:
        fail("value count mismatch")
    if prev != END_MINUTE:
        fail(f"last profile at minute {prev}, expected 17:59")
    return out, repeats


def to_le_bytes(vals: array.array) -> bytes:
    if U16_LE:
        return vals.tobytes()
    c = array.array("H", vals)
    c.byteswap()
    return c.tobytes()


def from_le_bytes(b: bytes) -> array.array:
    a = array.array("H")
    a.frombytes(b)
    if not U16_LE:
        a.byteswap()
    return a


# ------------------------------------------------------------------ stats ---

def sample_stats(vals: array.array) -> dict:
    n = len(vals)
    c = collections.Counter(vals)
    mode_value, mode_count = c.most_common(1)[0]
    mean = sum(vals) / n
    var = sum((v - mean) ** 2 for v in vals[::7]) / len(vals[::7])
    rows = [vals[r * N_EMIT:(r + 1) * N_EMIT] for r in (0, N_ROWS - 1)]
    st = {
        "min": min(vals), "max": max(vals), "mean": round(mean, 4),
        "distinct": len(c), "zero_fraction": round(c.get(0, 0) / n, 6),
        "mode_value": mode_value, "mode_share": round(mode_count / n, 6),
        "above_32767": sum(1 for v in vals if v > 32767),
    }
    if var <= 0 or st["min"] == st["max"]:
        fail("constant sample")
    if st["distinct"] < MIN_DISTINCT:
        fail(f"only {st['distinct']} distinct values")
    if st["mode_share"] >= MAX_MODE_SHARE:
        fail(f"value {mode_value} fills {st['mode_share']:.3f} of the sample")
    if rows[0] == rows[1]:
        fail("first and last profiles identical")
    return st


# --------------------------------------------------------------- selftest ---

def synth_file(date: str, seed: int) -> tuple[bytes, list[int]]:
    """Synthetic file; returns the raw bytes and the expected emitted values (gates 0..762)."""
    import random
    rng = random.Random(seed)
    zero = set(STATUS_ZERO_GATES)
    status_like = set(range(782, 793)) | set(range(798, 802))
    lines = [HEADER]
    vals = []
    for r in range(N_ROWS):
        row = [rng.choice((0, 0, 1, 2, 7, 150, 9999, 35097, 65535, rng.randrange(65536))) for _ in range(N_GATES)]
        for g in range(STATUS_FIRST, STATUS_LAST + 1):
            if g in zero:
                row[g] = 0
            elif g in status_like:
                row[g] = rng.randrange(6000, 52000)
        vals.extend(row[:N_EMIT])
        lines.append((expected_stamp(date, START_MINUTE + r) + " " + "".join(f"{v:05d} " for v in row)).encode("ascii"))
    return b"".join(l + b"\r\n" for l in lines), vals


def run_selftest() -> None:
    raw, vals = synth_file("2009-03-15", 7)
    assert len(raw) == FILE_SIZE and len(vals) == N_ROWS * N_EMIT
    a, ra = decode_fixed(raw, "2009-03-15")
    b, rb = decode_tokens(raw, "2009-03-15")
    assert list(a) == vals and list(b) == vals and ra == rb == 0, "decode mismatch"

    def set_minute(buf: bytes, row: int, hhmm: bytes) -> bytes:
        t = REC_LEN * (row + 1) + 9
        return buf[:t] + hhmm + buf[t + 5:]

    # stamp jitter seen in real files: skip then repeat, and repeat then skip
    jit = set_minute(raw, 2, b"12:03")                      # 12:01 12:03 12:03 12:04
    jit = set_minute(jit, 10, b"12:09")                     # 12:09 12:09 12:11
    for fn in (decode_fixed, decode_tokens):
        v, rep_ = fn(jit, "2009-03-15")
        assert list(v) == vals and rep_ == 2, (fn.__name__, rep_)
    le = to_le_bytes(a)
    assert le[:2] == bytes((vals[0] & 0xFF, vals[0] >> 8)) and list(from_le_bytes(le)) == vals

    def must_fail(buf: bytes, date: str, label: str) -> None:
        for fn in (decode_fixed, decode_tokens):
            try:
                fn(buf, date)
            except SystemExit:
                continue
            raise AssertionError(f"{fn.__name__} accepted {label}")

    off = REC_LEN * 5 + 15 + 6 * 10
    must_fail(raw[:off] + b"65536" + raw[off + 5:], "2009-03-15", "value > 65535")
    must_fail(raw[:off] + b"0012x" + raw[off + 5:], "2009-03-15", "non-digit")
    must_fail(raw[:off] + b"-0012" + raw[off + 5:], "2009-03-15", "negative")
    must_fail(raw, "2009-03-16", "wrong date")
    must_fail(set_minute(raw, 2, b"12:04"), "2009-03-15", "3-minute step")
    must_fail(set_minute(raw, 2, b"12:00"), "2009-03-15", "backward step")
    must_fail(set_minute(raw, 0, b"12:01"), "2009-03-15", "first stamp not 12:00")
    must_fail(set_minute(raw, N_ROWS - 1, b"17:58"), "2009-03-15", "last stamp not 17:59")
    must_fail(set_minute(raw, 2, b"12:6x"), "2009-03-15", "non-digit minute")
    must_fail(raw[:REC_LEN * N_ROWS], "2009-03-15", "359 rows")
    for g in (770, 763, 835):
        sb = REC_LEN * 7 + 15 + 6 * g
        must_fail(raw[:sb] + b"00001" + raw[sb + 5:], "2009-03-15", f"non-zero status-block gate {g}")
    h = 15 + 6 * 7
    must_fail(raw[:h] + b"00071" + raw[h + 5:], "2009-03-15", "altered gate lattice")
    print("selftest ok")


# --------------------------------------------------------------- commands ---

def cmd_check_meta(args) -> None:
    rows = load_sources(Path(args.sources))
    meta = json.loads(Path(args.meta).read_text(encoding="utf-8"))
    row = find_row(rows, meta.get("filename", ""))
    checks = {
        "uuid": (meta.get("uuid"), row["uuid"]),
        "checksum": (meta.get("checksum"), row["md5"]),
        "size": (str(meta.get("size")), str(row["size"])),
        "measurementDate": (meta.get("measurementDate"), row["date"]),
        "status": (meta.get("status"), "processed"),
        "site": (meta.get("site", {}).get("id"), "lindenberg"),
        "instrument.uuid": (meta.get("instrument", {}).get("uuid"), INSTRUMENT_UUID),
        "instrument.pid": (meta.get("instrument", {}).get("pid"), INSTRUMENT_PID),
        "instrument.serialNumber": (meta.get("instrument", {}).get("serialNumber"), "SPF"),
        "instrument.instrumentId": (meta.get("instrument", {}).get("instrumentId"), "ld40"),
    }
    bad = {k: v for k, v in checks.items() if v[0] != v[1]}
    if bad:
        fail(f"API record for {row['filename']} differs from the pin: {bad}")
    print(f"meta ok {row['filename']}")


def check_file(rows: list[dict], filename: str, path: Path) -> tuple[dict, array.array]:
    row = find_row(rows, filename)
    raw = path.read_bytes()
    if len(raw) != row["size"]:
        fail(f"{filename}: size {len(raw)} != {row['size']}")
    if md5_bytes(raw) != row["md5"]:
        fail(f"{filename}: md5 mismatch")
    vals, repeats = decode_fixed(raw, row["date"])
    return row, vals, repeats


def cmd_check_file(args) -> None:
    rows = load_sources(Path(args.sources))
    try:
        check_file(rows, args.filename, Path(args.file))
    except SystemExit as e:
        print(e, file=sys.stderr)
        raise SystemExit(1)
    print(f"file ok {args.filename}")


def sample_rel(row: dict) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{row['filename'][:-4]}.u16le.bin"


def index_row(row: dict, st: dict, sha: str) -> dict:
    n = N_ROWS * N_EMIT
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(row),
        "numeric_kind": "uint",
        "bit_width": 16,
        "endianness": "little",
        "element_size_bytes": 2,
        "sample_size_bytes": 2 * n,
        "value_count": n,
        "shape": [N_ROWS, N_EMIT],
        "axes": ["time_1min", "range_gate_10m"],
        "source_filename": row["filename"],
        "source_uuid": row["uuid"],
        "source_md5": row["md5"],
        "slot": row["slot"],
        "measurement_date": row["date"],
        "time_window_utc": "12:00-17:59",
        "sample_sha256": sha,
        **st,
    }


def cmd_build(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered):
        d.mkdir(parents=True, exist_ok=True)
    keep = {Path(sample_rel(r)).name for r in rows}
    for stale in out_dir.iterdir():
        if stale.name not in keep:
            stale.unlink()
    index = []
    seen = {}
    for row in rows:
        _, vals, repeats = check_file(rows, row["filename"], downloads / "bsc" / row["filename"])
        st = sample_stats(vals)
        st["timestamp_repeats"] = repeats
        payload = to_le_bytes(vals)
        sha = hashlib.sha256(payload).hexdigest()
        if sha in seen:
            fail(f"{row['filename']} duplicates {seen[sha]}")
        seen[sha] = row["filename"]
        dest = data_root / sample_rel(row)
        tmp = dest.with_suffix(".part")
        tmp.write_bytes(payload)
        os.replace(tmp, dest)
        index.append(index_row(row, st, sha))
        print(f"{row['filename']} zero={st['zero_fraction']:.3f} mode={st['mode_value']}:{st['mode_share']:.3f} "
              f"max={st['max']} distinct={st['distinct']}", flush=True)
    with open(index_dir / "samples.jsonl.part", "w", encoding="utf-8") as fh:
        for r in index:
            fh.write(json.dumps(r) + "\n")
    os.replace(index_dir / "samples.jsonl.part", index_dir / "samples.jsonl")
    summary = summarize(index)
    (filtered / "ingest_stats.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    check_manifest(Path(args.manifest), summary)


def summarize(index: list[dict]) -> dict:
    ms = sorted(r["mode_share"] for r in index)
    zf = sorted(r["zero_fraction"] for r in index)
    worst = sorted(index, key=lambda r: -r["mode_share"])[:5]
    return {
        "dataset_id": DATASET_ID,
        "sample_count": len(index),
        "total_values": sum(r["value_count"] for r in index),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in index),
        "median_values": sorted(r["value_count"] for r in index)[len(index) // 2],
        "global_max": max(r["max"] for r in index),
        "files_with_max_le_255": sum(1 for r in index if r["max"] <= 255),
        "max_min_median_max": (lambda m: [m[0], m[len(m) // 2], m[-1]])(sorted(r["max"] for r in index)),
        "distinct_min_median_max": (lambda m: [m[0], m[len(m) // 2], m[-1]])(sorted(r["distinct"] for r in index)),
        "files_mode_value_not_0": [[r["source_filename"], r["mode_value"]] for r in index if r["mode_value"] != 0],
        "zero_fraction_min_median_max": [zf[0], zf[len(zf) // 2], zf[-1]],
        "mode_share_min_median_max": [ms[0], ms[len(ms) // 2], ms[-1]],
        "files_mode_share_ge_0p8": [r["source_filename"] for r in index if r["mode_share"] >= 0.8],
        "worst_mode_share": [[r["source_filename"], r["mode_value"], r["mode_share"]] for r in worst],
        "files_with_timestamp_repeats": sum(1 for r in index if r["timestamp_repeats"]),
        "max_timestamp_repeats": max(r["timestamp_repeats"] for r in index),
        "first_date": index[0]["measurement_date"],
        "last_date": index[-1]["measurement_date"],
    }


def check_manifest(path: Path, summary: dict) -> None:
    manifest = tomllib.loads(path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    s = series[0]
    if s["sample_count"] != summary["sample_count"] or s["total_size_bytes"] != summary["total_size_bytes"]:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized "
             f"{summary['sample_count']}/{summary['total_size_bytes']}")


def cmd_verify(args) -> None:
    run_selftest()
    rows = load_sources(Path(args.sources))
    data_root = Path(args.data_root)
    downloads = Path(args.downloads)
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    index = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(index) != len(rows):
        fail(f"index has {len(index)} rows, sources {len(rows)}")
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    files = sorted(p.name for p in out_dir.iterdir())
    if files != sorted(Path(sample_rel(r)).name for r in rows):
        fail("sample directory does not hold exactly the pinned samples")
    hashes = set()
    for row, rec in zip(rows, index):
        src = (downloads / "bsc" / row["filename"]).read_bytes()
        if len(src) != row["size"] or md5_bytes(src) != row["md5"]:
            fail(f"{row['filename']}: source size/md5 mismatch")
        vals, repeats = decode_tokens(src, row["date"])
        sample = (data_root / sample_rel(row)).read_bytes()
        if sample != to_le_bytes(vals):
            fail(f"{row['filename']}: sample bytes differ from independent decode")
        back = from_le_bytes(sample)
        if back != vals:
            fail(f"{row['filename']}: little-endian round trip failed")
        st = sample_stats(back)
        st["timestamp_repeats"] = repeats
        sha = hashlib.sha256(sample).hexdigest()
        if sha in hashes:
            fail(f"{row['filename']}: duplicate sample")
        hashes.add(sha)
        expect = index_row(row, st, sha)
        if rec != expect:
            diff = {k: (rec.get(k), expect.get(k)) for k in set(rec) | set(expect) if rec.get(k) != expect.get(k)}
            fail(f"{row['filename']}: index row differs: {diff}")
        if os.path.getsize(data_root / rec["sample_path"]) != rec["sample_size_bytes"]:
            fail("sample size mismatch")
    summary = summarize(index)
    check_manifest(Path(args.manifest), summary)
    print(json.dumps(summary))
    print(f"verify ok: {summary['sample_count']} samples, {summary['total_size_bytes']} bytes")


def main() -> int:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    m = sub.add_parser("check-meta")
    m.add_argument("--sources", required=True)
    m.add_argument("--meta", required=True)
    f = sub.add_parser("check-file")
    f.add_argument("--sources", required=True)
    f.add_argument("--filename", required=True)
    f.add_argument("--file", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--sources", required=True)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        b.add_argument("--manifest", required=True)
    args = p.parse_args()
    if args.cmd == "selftest":
        run_selftest()
    elif args.cmd == "check-meta":
        cmd_check_meta(args)
    elif args.cmd == "check-file":
        cmd_check_file(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        cmd_verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
