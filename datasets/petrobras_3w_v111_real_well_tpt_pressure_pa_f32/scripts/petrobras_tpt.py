#!/usr/bin/env python3
"""Petrobras 3W v1.1.1 real-well P-TPT pressure -> float32 samples.

Subcommands
  check-blobs  verify the git blob SHA-1 of every downloaded CSV (download.sh)
  build        emit one little-endian float32 sample per kept real instance
  verify       independently re-derive every sample and the exclusion set
  selftest     exercise both parsers on small synthetic CSVs

Instance policy (identical in build and verify, implemented twice):
  a real instance is EXCLUDED WHOLE when its P-TPT column
    - has any empty cell                               -> missing_value
    - has a token that is not canonical '%.6e' text    -> noncanonical_token
    - has a value whose float32 rounding does not print
      back to the identical '%.6e' token               -> f32_roundtrip_inexact
    - is entirely zero                                 -> all_zero
    - is a single repeated value                       -> constant
    - has no data rows                                 -> no_rows
  second stage, over the instances that pass the rule above:
    candidates are taken in descending data_rows, ties by ascending
    source_path; a candidate is EXCLUDED WHOLE when more than 50% of its
    distinct row timestamps (column 0, exact text) are already covered by
    the union of timestamps of instances kept earlier from the same well
    (filename prefix WELL-NNNNN)                      -> overlap_duplicate
  otherwise all rows are kept in file order, one float32 per row.
"""
from __future__ import annotations

import argparse
import array
import csv
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "petrobras_3w_v111_real_well_tpt_pressure_pa_f32"
SERIES_ID = "tpt_pressure_pa_f32"
EXPECTED_HEADER = [
    "timestamp", "P-PDG", "P-TPT", "T-TPT", "P-MON-CKP", "T-JUS-CKP",
    "P-JUS-CKGL", "T-JUS-CKGL", "QGL", "class",
]
TARGET_COLUMN = "P-TPT"
PRECEDING_COLUMN = "P-PDG"
EXPECTED_SOURCES = 1019
MIN_KEPT = 300
TOKEN_RE = re.compile(r"-?[0-9]\.[0-9]{6}e[+-][0-9]{2}\Z")
MAX_PRIMARY_BYTES = 1_000_000_000
MIN_MEDIAN_VALUES = 1000
OVERLAP_MAX_FRACTION = 0.5


def read_sources(path: Path) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            rows.append(row)
    if len(rows) != EXPECTED_SOURCES:
        raise SystemExit(f"sources.tsv has {len(rows)} rows, expected {EXPECTED_SOURCES}")
    return rows


def sample_name(src: dict) -> str:
    return f"class{src['event_class']}__{src['instance']}.bin"


def csv_path(csv_dir: Path, src: dict) -> Path:
    return csv_dir / src["event_class"] / f"{src['instance']}.csv"


# --------------------------------------------------------------------------
# check-blobs

def cmd_check_blobs(args) -> int:
    bad = 0
    for src in read_sources(Path(args.sources)):
        path = csv_path(Path(args.csv_dir), src)
        data = path.read_bytes()
        digest = hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()
        if digest != src["git_blob_sha1"]:
            print(f"git blob SHA-1 mismatch {src['source_path']}: {digest}", file=sys.stderr)
            path.unlink()
            bad += 1
    if bad:
        print(f"{bad} files failed the blob check and were removed; re-run download.sh", file=sys.stderr)
        return 1
    print(f"git blob SHA-1 OK for {EXPECTED_SOURCES} files")
    return 0


# --------------------------------------------------------------------------
# build (csv.reader + struct path)

def build_parse(path: Path) -> tuple[str, list[float] | None, int, list[str]]:
    with path.open(encoding="ascii", newline="") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        if header != EXPECTED_HEADER:
            raise SystemExit(f"unexpected header in {path}: {header}")
        col = header.index(TARGET_COLUMN)
        if header[col - 1] != PRECEDING_COLUMN:
            raise SystemExit(f"{TARGET_COLUMN} is not the column after {PRECEDING_COLUMN} in {path}")
        tokens = []
        stamps = []
        for lineno, row in enumerate(reader, start=2):
            if len(row) != len(header):
                raise SystemExit(f"{path}:{lineno}: {len(row)} fields, expected {len(header)}")
            tokens.append(row[col])
            stamps.append(row[0])
    n = len(tokens)
    if n == 0:
        return "no_rows", None, 0, stamps
    if any(t == "" for t in tokens):
        return "missing_value", None, n, stamps
    if any(TOKEN_RE.match(t) is None for t in tokens):
        return "noncanonical_token", None, n, stamps
    values = []
    for t in tokens:
        v = float(t)
        try:
            f = struct.unpack("<f", struct.pack("<f", v))[0]
        except OverflowError:
            return "f32_roundtrip_inexact", None, n, stamps
        if format(f, ".6e") != t:
            return "f32_roundtrip_inexact", None, n, stamps
        values.append(f)
    if all(v == 0.0 for v in values):
        return "all_zero", None, n, stamps
    if min(values) == max(values):
        return "constant", None, n, stamps
    return "kept", values, n, stamps


def build_overlap_excluded(cands: list[tuple[str, str, int, list[str]]]) -> set[str]:
    """cands: (source_path, well_id, data_rows, timestamps). Returns excluded paths."""
    order = sorted(cands, key=lambda c: (-c[2], c[0]))
    union: dict[str, set[str]] = {}
    excluded = set()
    for path, well, _, stamps in order:
        mine = set(stamps)
        seen = union.setdefault(well, set())
        covered = len(mine & seen)
        if covered > OVERLAP_MAX_FRACTION * len(mine):
            excluded.add(path)
            continue
        seen |= mine
    return excluded


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    csv_dir = data_root / "downloads" / DATASET_ID / "csv"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, index_dir, filtered_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()

    sources = read_sources(Path(args.sources))
    index_rows = []
    audit_rows = []
    reasons: dict[str, int] = {}
    exact_decimal = 0
    total_values = 0
    parsed = []
    cands = []
    for i, src in enumerate(sources, start=1):
        status, values, nrows, stamps = build_parse(csv_path(csv_dir, src))
        parsed.append([src, status, values, nrows])
        if values is not None:
            cands.append((src["source_path"], src["instance"].split("_")[0], nrows, stamps))
        if i % 100 == 0:
            print(f"parsed {i}/{len(sources)}", flush=True)
    overlap = build_overlap_excluded(cands)
    del cands
    for entry in parsed:
        if entry[0]["source_path"] in overlap:
            entry[1], entry[2] = "overlap_duplicate", None
            print(f"overlap_duplicate: {entry[0]['source_path']} ({entry[3]} rows)", flush=True)

    for i, (src, status, values, nrows) in enumerate(parsed, start=1):
        reasons[status] = reasons.get(status, 0) + 1
        audit_rows.append((src["event_class"], src["instance"], src["source_path"], nrows, status))
        if values is None:
            continue
        payload = struct.pack("<%df" % len(values), *values)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(src)}"
        (data_root / rel).write_bytes(payload)
        exact_decimal += sum(1 for v in values if v == float(format(v, ".6e")))
        total_values += len(values)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "float_format": "ieee754",
            "source_path": src["source_path"],
            "source_git_blob_sha1": src["git_blob_sha1"],
            "event_class": int(src["event_class"]),
            "well_id": src["instance"].split("_")[0],
            "min_value": min(values),
            "max_value": max(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
        })
        if i % 100 == 0:
            print(f"written {i}/{len(sources)} kept={len(index_rows)}", flush=True)

    with (index_dir / "samples.jsonl").open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (filtered_dir / "instance_audit.tsv").open("w", encoding="utf-8") as fh:
        fh.write("event_class\tinstance\tsource_path\tdata_rows\tstatus\n")
        for row in audit_rows:
            fh.write("\t".join(str(x) for x in row) + "\n")

    counts = [r["value_count"] for r in index_rows]
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "sources": len(sources),
        "status_counts": reasons,
        "kept_samples": len(index_rows),
        "kept_by_class": {c: sum(1 for r in index_rows if r["event_class"] == c)
                          for c in sorted({r["event_class"] for r in index_rows})},
        "kept_wells": len({r["well_id"] for r in index_rows}),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": statistics.median(counts) if counts else 0,
        "min_values": min(counts) if counts else 0,
        "max_values": max(counts) if counts else 0,
        "values_exact_in_f32": exact_decimal,
        "global_min": min(r["min_value"] for r in index_rows) if index_rows else None,
        "global_max": max(r["max_value"] for r in index_rows) if index_rows else None,
    }
    (filtered_dir / "build_summary.json").write_text(json.dumps(summary, indent=1) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=1))
    if len(index_rows) < MIN_KEPT:
        raise SystemExit(f"only {len(index_rows)} instances kept (< {MIN_KEPT})")
    if total_bytes > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output exceeds 1 GB cap")
    return 0


# --------------------------------------------------------------------------
# verify (raw byte split + array('f') path)

def verify_parse(path: Path) -> tuple[str, bytes | None, int, list[bytes]]:
    lines = path.read_bytes().split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    header = lines[0].decode("ascii").split(",")
    if header != EXPECTED_HEADER:
        raise SystemExit(f"unexpected header in {path}")
    col = [i for i, name in enumerate(header) if name == TARGET_COLUMN]
    if len(col) != 1 or header[col[0] - 1] != PRECEDING_COLUMN:
        raise SystemExit(f"bad {TARGET_COLUMN} column placement in {path}")
    col = col[0]
    width = len(header)
    tokens = []
    stamps = []
    for raw in lines[1:]:
        fields = raw.split(b",")
        if len(fields) != width:
            raise SystemExit(f"{path}: malformed row with {len(fields)} fields")
        tokens.append(fields[col].decode("ascii"))
        stamps.append(fields[0])
    n = len(tokens)
    if n == 0:
        return "no_rows", None, 0, stamps
    if "" in tokens:
        return "missing_value", None, n, stamps
    for t in tokens:
        mant, _, exp = t.partition("e")
        digits = mant.lstrip("-")
        if not (len(digits) == 8 and digits[1] == "." and digits[0].isdigit() and digits[2:].isdigit()
                and len(exp) == 3 and exp[0] in "+-" and exp[1:].isdigit() and mant.count("-") <= 1
                and (mant[0] != "-" or len(mant) == 9)):
            return "noncanonical_token", None, n, stamps
    doubles = [float(t) for t in tokens]
    if any(not math.isfinite(d) or abs(d) > 3.4028234663852886e38 for d in doubles):
        return "f32_roundtrip_inexact", None, n, stamps
    singles = array.array("f", doubles)
    for t, f in zip(tokens, singles):
        if "%.6e" % f != t:
            return "f32_roundtrip_inexact", None, n, stamps
    if not any(singles):
        return "all_zero", None, n, stamps
    first = singles[0]
    if all(f == first for f in singles):
        return "constant", None, n, stamps
    if sys.byteorder != "little":
        singles.byteswap()
    return "kept", singles.tobytes(), n, stamps


def verify_overlap_excluded(cands: list[dict]) -> set[str]:
    """Independent second stage: per-well owner map instead of set unions.
    cands: dicts with path, well, rows, stamps (bytes)."""
    by_well: dict[str, list[dict]] = {}
    for c in cands:
        by_well.setdefault(c["well"], []).append(c)
    excluded = set()
    for well in sorted(by_well):
        group = sorted(by_well[well], key=lambda c: c["path"])
        group.sort(key=lambda c: c["rows"], reverse=True)  # stable: path breaks ties
        owner: dict[bytes, int] = {}
        for k, c in enumerate(group):
            distinct = dict.fromkeys(c["stamps"])
            hits = sum(1 for t in distinct if t in owner)
            if 2 * hits > len(distinct):
                excluded.add(c["path"])
            else:
                for t in distinct:
                    owner.setdefault(t, k)
    return excluded


def verify_pairwise_overlap(kept: list[dict]) -> list[str]:
    """Assert no two kept same-well samples share > 50% of the shorter one's timestamps."""
    problems = []
    by_well: dict[str, list[dict]] = {}
    for c in kept:
        by_well.setdefault(c["well"], []).append(c)
    for well, group in by_well.items():
        holders: dict[bytes, list[int]] = {}
        sizes = []
        for k, c in enumerate(group):
            distinct = set(c["stamps"])
            sizes.append(len(distinct))
            for t in distinct:
                holders.setdefault(t, []).append(k)
        shared: dict[tuple[int, int], int] = {}
        for ks in holders.values():
            if len(ks) > 1:
                for a in range(len(ks)):
                    for b in range(a + 1, len(ks)):
                        pair = (ks[a], ks[b])
                        shared[pair] = shared.get(pair, 0) + 1
        for (a, b), cnt in shared.items():
            if cnt > OVERLAP_MAX_FRACTION * min(sizes[a], sizes[b]):
                problems.append(f"kept same-well overlap {group[a]['path']} / {group[b]['path']}: {cnt} shared timestamps")
    return problems


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    csv_dir = data_root / "downloads" / DATASET_ID / "csv"
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    audit_path = data_root / "filtered" / DATASET_ID / "instance_audit.tsv"
    errors: list[str] = []

    index_rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        errors.append("duplicate sample_path in index")
    with audit_path.open(encoding="utf-8", newline="") as fh:
        audit = {(r["event_class"], r["instance"]): r["status"] for r in csv.DictReader(fh, delimiter="\t")}

    sources = read_sources(Path(args.sources))
    expected_paths = set()
    counts = []
    total_bytes = 0
    digests = set()
    reasons: dict[str, int] = {}
    parsed = []
    cands = []
    for i, src in enumerate(sources, start=1):
        status, payload, nrows, stamps = verify_parse(csv_path(csv_dir, src))
        parsed.append([src, status, payload, nrows])
        if payload is not None:
            cands.append({"path": src["source_path"], "well": src["instance"][:10],
                          "rows": nrows, "stamps": stamps})
    overlap = verify_overlap_excluded(cands)
    kept_cands = [c for c in cands if c["path"] not in overlap]
    errors.extend(verify_pairwise_overlap(kept_cands))
    del cands, kept_cands
    for entry in parsed:
        if entry[0]["source_path"] in overlap:
            entry[1], entry[2] = "overlap_duplicate", None
    for i, (src, status, payload, nrows) in enumerate(parsed, start=1):
        reasons[status] = reasons.get(status, 0) + 1
        if audit.get((src["event_class"], src["instance"])) != status:
            errors.append(f"audit status mismatch for {src['source_path']}: build={audit.get((src['event_class'], src['instance']))} verify={status}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{sample_name(src)}"
        if payload is None:
            if rel in by_path or (data_root / rel).exists():
                errors.append(f"excluded instance has output: {rel}")
            continue
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            errors.append(f"missing index row for {rel}")
            continue
        actual = (data_root / rel).read_bytes() if (data_root / rel).exists() else b""
        if actual != payload:
            errors.append(f"sample bytes differ from independent re-derivation: {rel}")
            continue
        n = len(payload) // 4
        stored = struct.unpack("<%df" % n, payload)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": n, "float_format": "ieee754",
            "source_path": src["source_path"], "source_git_blob_sha1": src["git_blob_sha1"],
            "event_class": int(src["event_class"]), "min_value": min(stored), "max_value": max(stored),
            "sha256": hashlib.sha256(payload).hexdigest(), "well_id": src["instance"][:10],
        }
        for key, want in checks.items():
            if row.get(key) != want:
                errors.append(f"{rel}: index {key}={row.get(key)!r} expected {want!r}")
        if n != nrows:
            errors.append(f"{rel}: {n} values for {nrows} rows")
        if len(set(stored)) < 2:
            errors.append(f"{rel}: constant sample")
        if checks["sha256"] in digests:
            errors.append(f"{rel}: duplicate sample content")
        digests.add(checks["sha256"])
        counts.append(n)
        total_bytes += len(payload)
        if i % 100 == 0:
            print(f"verified {i}/{len(sources)}", flush=True)

    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != expected_paths:
        errors.append(f"sample directory mismatch: extra={sorted(on_disk - expected_paths)[:5]} missing={sorted(expected_paths - on_disk)[:5]}")
    if set(by_path) != expected_paths:
        errors.append("index rows do not match the expected kept set")
    if len(counts) < MIN_KEPT:
        errors.append(f"only {len(counts)} kept samples")
    if counts and statistics.median(counts) < MIN_MEDIAN_VALUES:
        errors.append(f"median sample length {statistics.median(counts)} < {MIN_MEDIAN_VALUES}")
    if total_bytes > MAX_PRIMARY_BYTES:
        errors.append("primary bytes exceed 1 GB")

    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest series missing")
    else:
        if series[0]["sample_count"] != len(counts):
            errors.append(f"manifest sample_count {series[0]['sample_count']} != realized {len(counts)}")
        if series[0]["total_size_bytes"] != total_bytes:
            errors.append(f"manifest total_size_bytes {series[0]['total_size_bytes']} != realized {total_bytes}")

    print(json.dumps({"status_counts": reasons, "kept": len(counts), "total_values": sum(counts),
                      "total_size_bytes": total_bytes,
                      "median_values": statistics.median(counts) if counts else 0}, indent=1))
    if errors:
        for e in errors[:50]:
            print("ERROR", e, file=sys.stderr)
        print(f"verify FAILED with {len(errors)} errors", file=sys.stderr)
        return 1
    print("verify OK")
    return 0


# --------------------------------------------------------------------------
# selftest

def cmd_selftest(args) -> int:
    tmp = Path(args.tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    head = ",".join(EXPECTED_HEADER) + "\n"

    def row(tpt: str) -> str:
        return f"2017-01-01 00:00:00.000000,0.000000e+00,{tpt},1.0e+02,1.0e+06,1.0e+02,1.0e+06,,0.000000e+00,0\n"

    cases = {
        "kept": ["1.664617e+07", "1.664609e+07", "1.664609e+07", "3.300000e+07", "-1.250000e+05", "0.000000e+00"],
        "missing_value": ["1.664617e+07", "", "1.664609e+07"],
        "noncanonical_token": ["1.664617e+07", "16646090", "1.664609e+07"],
        "f32_roundtrip_inexact": ["1.664617e+07", "9.999040e+09"],
        "all_zero": ["0.000000e+00", "0.000000e+00"],
        "constant": ["1.664617e+07", "1.664617e+07"],
        "no_rows": [],
    }
    # confirm the inexact case really is inexact before relying on it
    probe = [t for t in cases["f32_roundtrip_inexact"][1:]
             if format(struct.unpack("<f", struct.pack("<f", float(t)))[0], ".6e") != t]
    assert probe, "synthetic inexact tokens are all exact; pick others"
    for name, toks in cases.items():
        path = tmp / f"{name}.csv"
        path.write_text(head + "".join(row(t) for t in toks), encoding="ascii")
        s1, v1, n1, _ = build_parse(path)
        s2, b2, n2, _ = verify_parse(path)
        assert s1 == s2 == name, (name, s1, s2)
        assert n1 == n2 == len(toks)
        if name == "kept":
            b1 = struct.pack("<%df" % len(v1), *v1)
            assert b1 == b2, "build/verify byte mismatch"
            assert struct.unpack("<%df" % len(toks), b1) == tuple(float(t) for t in toks)

    # second stage: same-well overlap. A = 100 s window, B = 40 s sub-window of
    # A (excluded), C = 60 s window sharing 10 s with A (kept), D = other well
    # with exactly A's timestamps (kept: different well), E = same well as A
    # sharing only one boundary second (kept).
    def window(start: int, length: int) -> list[str]:
        return [f"2017-01-01 {(start + k) // 3600:02d}:{(start + k) // 60 % 60:02d}:{(start + k) % 60:02d}.000000"
                for k in range(length)]
    windows = {
        "WELL-00001_20170101000000": window(0, 100),
        "WELL-00001_20170101000020": window(20, 40),
        "WELL-00001_20170101000130": window(90, 60),
        "WELL-00002_20170101000000": window(0, 100),
        "WELL-00001_20170101000229": window(149, 30),
    }
    b_cands, v_cands = [], []
    for inst, stamps in windows.items():
        path = tmp / f"{inst}.csv"
        body = "".join(f"{ts},0.000000e+00,1.66{k % 10}000e+07,1.0e+02,1.0e+06,1.0e+02,1.0e+06,,0.000000e+00,0\n"
                       for k, ts in enumerate(stamps))
        path.write_text(head + body, encoding="ascii")
        s1, v1, n1, t1 = build_parse(path)
        s2, b2, n2, t2 = verify_parse(path)
        assert s1 == s2 == "kept" and n1 == n2 == len(stamps)
        assert t1 == stamps and [t.decode("ascii") for t in t2] == stamps
        b_cands.append((inst, inst.split("_")[0], n1, t1))
        v_cands.append({"path": inst, "well": inst[:10], "rows": n2, "stamps": t2})
    want = {"WELL-00001_20170101000020"}
    got_b = build_overlap_excluded(b_cands)
    got_v = verify_overlap_excluded(v_cands)
    assert got_b == got_v == want, (got_b, got_v)
    assert not verify_pairwise_overlap([c for c in v_cands if c["path"] not in want])
    assert verify_pairwise_overlap(v_cands), "pairwise check missed the sub-window"
    print("selftest OK:", ", ".join(cases), "+ overlap_duplicate")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-blobs")
    p.add_argument("--sources", required=True)
    p.add_argument("--csv-dir", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--sources", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--tmp", required=True)
    args = ap.parse_args()
    return {"check-blobs": cmd_check_blobs, "build": cmd_build, "verify": cmd_verify,
            "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
