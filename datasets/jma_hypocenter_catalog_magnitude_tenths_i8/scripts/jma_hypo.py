#!/usr/bin/env python3
"""JMA Seismological Bulletin hypocenter catalog -> JMA magnitude (Mj) in tenths, int8.

Subcommands:
  selftest   decoder unit tests on synthetic 96-char records
  validate   semantic validation of downloaded yearly zips (used by download.sh)
  build      emit one int8 sample per yearly catalog file + samples.jsonl
  verify     independent re-derivation (separate decoder) and output checks

Record format (fmthyp_j.html / hypfmt_j.html): fixed 96-byte ASCII records,
one event per line, LF-terminated (97 bytes per line in the zip member).
  col 1      record header  J (JMA) / U (USGS) / I (other international)
  col 2-5    origin year
  col 6-7    origin month
  col 53-54  magnitude 1, F2.1 (tenths); negative codes:
             '-1'..'-9' = -0.1..-0.9, 'A0'..'A9' = -1.0..-1.9,
             'B0'..'B9' = -2.0..-2.9, 'C0'..'C9' = -3.0..-3.9; '  ' = none
             '-0' (undocumented, a single J/V record in h2016) = -0.0 -> 0,
             counted per file as neg_zero_fields
  col 55     magnitude 1 type: J D d V v (JMA), W (Mw), B S (other agency),
             ' ' = none
Kept: header J and magnitude-1 type in {D, d, V, v}. Everything else is
counted per file and dropped. Any undecodable magnitude field, unknown type,
blank/non-blank mismatch between value and type, malformed record, or wrong
year is a fatal error.

Pure standard library.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "jma_hypocenter_catalog_magnitude_tenths_i8"
SERIES_ID = "jma_mj_tenths_i8"
RECORD_LEN = 96
LINE_LEN = 97
KEEP_HEADERS = {ord("J")}
KEEP_TYPES = {ord("D"), ord("d"), ord("V"), ord("v")}
KNOWN_HEADERS = {ord("J"), ord("U"), ord("I")}
KNOWN_TYPES = {ord(c) for c in "JDdVvWBS "}
EXPECTED_SAMPLES = 28
MIN_VALUES_PER_SAMPLE = 1000
MIN_DISTINCT_PER_SAMPLE = 20


class DecodeError(ValueError):
    pass


# ---------------------------------------------------------------- decoder A
def decode_mag(field: bytes) -> int | None:
    """Arithmetic decoder (used by build). Returns tenths or None for blank."""
    if len(field) != 2:
        raise DecodeError(f"magnitude field must be 2 bytes: {field!r}")
    a, b = field[0], field[1]
    if a == 0x20 and b == 0x20:
        return None
    if not (0x30 <= b <= 0x39):
        raise DecodeError(f"undecodable magnitude field {field!r}")
    d = b - 0x30
    if 0x30 <= a <= 0x39:
        return (a - 0x30) * 10 + d
    if a == ord("-"):
        return -d  # '-0' is -0.0 == 0 (undocumented, seen once in h2016)
    if a in (ord("A"), ord("B"), ord("C")):
        return -((a - ord("A") + 1) * 10 + d)
    raise DecodeError(f"undecodable magnitude field {field!r}")


# ---------------------------------------------------------------- decoder B
def _table_b() -> dict[bytes, int]:
    """Independent lookup table built from the documented string forms."""
    table: dict[bytes, int] = {}
    for v in range(0, 100):
        table[f"{v:02d}".encode()] = v
    for n in range(1, 10):
        table[f"-{n}".encode()] = -n
    table[b"-0"] = 0  # negative zero, undocumented; one record in h2016
    for prefix, units in (("A", 1), ("B", 2), ("C", 3)):
        for n in range(10):
            table[f"{prefix}{n}".encode()] = -int(f"{units}{n}")
    return table


TABLE_B = _table_b()


def decode_mag_b(field: bytes) -> int | None:
    if field == b"  ":
        return None
    try:
        return TABLE_B[field]
    except KeyError:
        raise DecodeError(f"undecodable magnitude field {field!r}") from None


# ---------------------------------------------------------------- shared I/O
def load_sources(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="ascii").splitlines()
    header = lines[0].split("\t")
    for line in lines[1:]:
        if not line.strip():
            continue
        rows.append(dict(zip(header, line.split("\t"))))
    if len(rows) != EXPECTED_SAMPLES:
        raise SystemExit(f"sources.tsv lists {len(rows)} files, expected {EXPECTED_SAMPLES}")
    return rows


def read_member(zip_path: Path, src: dict) -> bytes:
    with zipfile.ZipFile(zip_path) as zf:
        names = zf.namelist()
        if names != [src["member_name"]]:
            raise SystemExit(f"{zip_path.name}: unexpected members {names}")
        info = zf.getinfo(src["member_name"])
        if info.file_size != int(src["member_size"]):
            raise SystemExit(f"{zip_path.name}: member size {info.file_size} != pinned {src['member_size']}")
        if f"{info.CRC:08x}" != src["member_crc32"]:
            raise SystemExit(f"{zip_path.name}: member CRC {info.CRC:08x} != pinned {src['member_crc32']}")
        data = zf.read(src["member_name"])  # zipfile checks CRC-32 on read
    if zlib.crc32(data) & 0xFFFFFFFF != int(src["member_crc32"], 16):
        raise SystemExit(f"{zip_path.name}: recomputed CRC mismatch")
    return data


def expected_period(file_id: str) -> tuple[bytes, set[bytes]]:
    stem = file_id[1:]
    year = stem[:4].encode()
    if len(stem) == 6:  # h199710 = Oct-Dec 1997
        months = {f"{m:02d}".encode() for m in range(int(stem[4:]), 13)}
    else:
        months = {f"{m:02d}".encode() for m in range(1, 13)}
    return year, months


def iter_records(data: bytes, file_id: str):
    if len(data) % LINE_LEN:
        raise SystemExit(f"{file_id}: member length {len(data)} is not a multiple of {LINE_LEN}")
    year, months = expected_period(file_id)
    for off in range(0, len(data), LINE_LEN):
        rec = data[off:off + RECORD_LEN]
        if data[off + RECORD_LEN] != 0x0A:
            raise SystemExit(f"{file_id}: record at byte {off} is not LF-terminated 96-char")
        if rec[0] not in KNOWN_HEADERS:
            raise SystemExit(f"{file_id}: unknown record header {rec[:1]!r} at byte {off}")
        if rec[1:5] != year or rec[5:7] not in months:
            raise SystemExit(f"{file_id}: record at byte {off} outside period: {rec[1:7]!r}")
        yield off, rec


def check_type_value(file_id: str, off: int, value, mtype: int) -> None:
    if mtype not in KNOWN_TYPES:
        raise SystemExit(f"{file_id}: unknown magnitude type {chr(mtype)!r} at byte {off}")
    if (value is None) != (mtype == 0x20):
        raise SystemExit(f"{file_id}: magnitude value/type blank mismatch at byte {off}")


def extract(data: bytes, file_id: str, decoder) -> tuple[bytearray, dict]:
    out = bytearray()
    headers = collections.Counter()
    cross = collections.Counter()
    neg_zero = 0
    for off, rec in iter_records(data, file_id):
        try:
            value = decoder(rec[52:54])
        except DecodeError as exc:
            raise SystemExit(f"{file_id}: byte {off}: {exc}") from None
        mtype = rec[54]
        if rec[52:54] == b"-0":
            neg_zero += 1
        check_type_value(file_id, off, value, mtype)
        headers[chr(rec[0])] += 1
        key = f"{chr(rec[0])}:{'blank' if mtype == 0x20 else chr(mtype)}"
        cross[key] += 1
        if rec[0] in KEEP_HEADERS and mtype in KEEP_TYPES:
            if not -39 <= value <= 99:
                raise SystemExit(f"{file_id}: kept magnitude {value} out of range at byte {off}")
            out.append(value & 0xFF)
    return out, {"headers": dict(sorted(headers.items())), "header_type": dict(sorted(cross.items())),
                 "neg_zero_fields": neg_zero}


def int8_values(raw: bytes) -> list[int]:
    return [b - 256 if b > 127 else b for b in raw]


def series_stats(raw: bytes) -> dict:
    vals = int8_values(raw)
    counts = collections.Counter(vals)
    n = len(vals)
    top_value, top_count = counts.most_common(1)[0]
    entropy = -sum(c / n * math.log2(c / n) for c in counts.values())
    return {
        "value_count": n,
        "min": min(vals),
        "max": max(vals),
        "distinct": len(counts),
        "top_value": top_value,
        "top_share": round(top_count / n, 6),
        "negative_share": round(sum(c for v, c in counts.items() if v < 0) / n, 6),
        "entropy_bits": round(entropy, 4),
    }


def paths(repo_root: Path, data_dir: str) -> dict[str, Path]:
    root = (repo_root / data_dir) if not Path(data_dir).is_absolute() else Path(data_dir)
    return {
        "root": root,
        "downloads": root / "downloads" / DATASET_ID,
        "filtered": root / "filtered" / DATASET_ID,
        "samples": root / "samples" / DATASET_ID / SERIES_ID,
        "index": root / "index" / DATASET_ID,
    }


# ---------------------------------------------------------------- selftest
def _rec(header: str, mag: str, mtype: str, year: str = "2016", month: str = "04") -> bytes:
    body = f"{header}{year}{month}" + "0" * 45  # cols 1..52
    body = body[:52] + mag + mtype
    body = body.ljust(RECORD_LEN, " ")
    assert len(body) == RECORD_LEN
    return body.encode()


def selftest() -> None:
    cases = {
        b"00": 0, b"09": 9, b"10": 10, b"73": 73, b"90": 90, b"99": 99,
        b"-1": -1, b"-5": -5, b"-9": -9,
        b"A0": -10, b"A9": -19, b"B0": -20, b"B4": -24, b"C0": -30, b"C9": -39,
        b"-0": 0, b"  ": None,
    }
    for field, want in cases.items():
        for dec in (decode_mag, decode_mag_b):
            got = dec(field)
            assert got == want, (dec.__name__, field, got, want)
    bad = [b" 0", b" 5", b"5 ", b"D0", b"a0", b"--", b"1.", b"X9", b"-A", b"A-", b"\x00\x00"]
    for field in bad:
        for dec in (decode_mag, decode_mag_b):
            try:
                dec(field)
            except DecodeError:
                continue
            raise AssertionError(f"{dec.__name__} accepted {field!r}")
    # Exhaustive agreement of the two decoders over all printable 2-byte fields.
    for a in range(0x20, 0x7F):
        for b in range(0x20, 0x7F):
            f = bytes((a, b))
            ra = rb = "err"
            try:
                ra = decode_mag(f)
            except DecodeError:
                pass
            try:
                rb = decode_mag_b(f)
            except DecodeError:
                pass
            assert ra == rb, (f, ra, rb)
    # Record-level filtering on a synthetic member.
    recs = [
        _rec("J", "25", "V"), _rec("J", "-3", "v"), _rec("J", "A2", "D"), _rec("J", "C9", "d"),
        _rec("J", "  ", " "), _rec("U", "51", "B"), _rec("J", "68", "W"), _rec("I", "47", "S"),
        _rec("U", "40", "V"), _rec("J", "33", "J"), _rec("J", "00", "V"), _rec("J", "-0", "V"),
    ]
    data = b"".join(r + b"\n" for r in recs)
    for dec in (decode_mag, decode_mag_b):
        out, st = extract(data, "h2016", dec)
        assert int8_values(out) == [25, -3, -12, -39, 0, 0], int8_values(out)
        assert st["neg_zero_fields"] == 1
        assert st["header_type"]["J:blank"] == 1 and st["header_type"]["U:V"] == 1
    # Fatal conditions.
    fatal = [
        [_rec("J", "2x", "V")],          # undecodable mag
        [_rec("J", "  ", "V")],          # blank value with type
        [_rec("J", "25", " ")],          # value without type
        [_rec("J", "25", "Q")],          # unknown type
        [_rec("X", "25", "V")],          # unknown header
        [_rec("J", "25", "V", year="2015")],  # wrong year
    ]
    for case in fatal:
        blob = b"".join(r + b"\n" for r in case)
        try:
            extract(blob, "h2016", decode_mag)
        except SystemExit:
            continue
        raise AssertionError(f"accepted fatal case {case!r}")
    try:
        extract(_rec("J", "25", "V") + b"\r", "h2016", decode_mag)
        raise AssertionError("accepted CR-terminated record")
    except SystemExit:
        pass
    # h199710 period check.
    ok = _rec("J", "11", "V", year="1997", month="10") + b"\n"
    assert int8_values(extract(ok, "h199710", decode_mag)[0]) == [11]
    try:
        extract(_rec("J", "11", "V", year="1997", month="09") + b"\n", "h199710", decode_mag)
        raise AssertionError("accepted Sep-1997 record in h199710")
    except SystemExit:
        pass
    print("selftest ok: decoders agree on all 9025 printable fields; filtering and fatal cases pass")


# ---------------------------------------------------------------- commands
def cmd_validate(args) -> None:
    p = paths(Path(args.repo_root), args.data_dir)
    total = 0
    for src in load_sources(Path(args.sources)):
        zp = p["downloads"] / src["filename"]
        data = read_member(zp, src)
        n = len(data) // LINE_LEN
        if n != int(src["record_count"]):
            raise SystemExit(f"{src['filename']}: {n} records != pinned {src['record_count']}")
        out, _ = extract(data, src["file_id"], decode_mag)
        if len(out) < MIN_VALUES_PER_SAMPLE:
            raise SystemExit(f"{src['filename']}: only {len(out)} JMA-magnitude events")
        total += len(out)
        print(f"valid {src['filename']} records={n} kept={len(out)}")
    print(f"validate ok files={EXPECTED_SAMPLES} kept_values={total}")


def cmd_build(args) -> None:
    selftest()
    p = paths(Path(args.repo_root), args.data_dir)
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)
    for old in p["samples"].glob("*.bin"):
        old.unlink()
    rows, per_file = [], []
    agg = collections.Counter()
    for src in load_sources(Path(args.sources)):
        zp = p["downloads"] / src["filename"]
        data = read_member(zp, src)
        out, st = extract(data, src["file_id"], decode_mag)
        stats = series_stats(out)
        if stats["value_count"] < MIN_VALUES_PER_SAMPLE or stats["distinct"] < MIN_DISTINCT_PER_SAMPLE:
            raise SystemExit(f"{src['file_id']}: degenerate output {stats}")
        sample = p["samples"] / f"{src['file_id']}.bin"
        sample.write_bytes(bytes(out))
        records = len(data) // LINE_LEN
        dropped = {k: v for k, v in st["header_type"].items()
                   if not (k[0] == "J" and k[2:] in ("D", "d", "V", "v"))}
        per_file.append({
            "file_id": src["file_id"], "records": records, "kept": len(out),
            "dropped": records - len(out), "dropped_share": round((records - len(out)) / records, 6),
            "dropped_by_header_type": dropped, **st, **stats,
            "sha256": hashlib.sha256(out).hexdigest(),
        })
        agg.update(int8_values(out))
        rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(sample.relative_to(p["root"])),
            "numeric_kind": "int",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": len(out),
            "value_count": len(out),
            "source_file": src["filename"],
            "source_member": src["member_name"],
            "min": stats["min"],
            "max": stats["max"],
            "sha256": per_file[-1]["sha256"],
        })
        print(f"built {src['file_id']} records={records} kept={len(out)} dropped_share="
              f"{per_file[-1]['dropped_share']:.4f} min={stats['min']} max={stats['max']} "
              f"top={stats['top_value']}@{stats['top_share']:.4f} H={stats['entropy_bits']}")
    with (p["index"] / "samples.jsonl").open("w", encoding="ascii") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    n = sum(agg.values())
    top_v, top_c = agg.most_common(1)[0]
    summary = {
        "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_count": len(rows),
        "total_values": n, "total_bytes": n,
        "aggregate_top_value": top_v, "aggregate_top_share": round(top_c / n, 6),
        "aggregate_min": min(agg), "aggregate_max": max(agg), "aggregate_distinct": len(agg),
        "per_file": per_file,
    }
    (p["filtered"] / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    print(f"build ok samples={len(rows)} values={n} bytes={n} top={top_v}@{top_c / n:.4f} "
          f"range={min(agg)}..{max(agg)} distinct={len(agg)}")


def cmd_verify(args) -> None:
    import tomllib

    selftest()
    p = paths(Path(args.repo_root), args.data_dir)
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise SystemExit("manifest must declare exactly one primary series " + SERIES_ID)
    rows = [json.loads(l) for l in (p["index"] / "samples.jsonl").read_text(encoding="ascii").splitlines() if l]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path rows in index")
    on_disk = sorted(x.name for x in p["samples"].glob("*"))
    sources = load_sources(Path(args.sources))
    if on_disk != sorted(f"{s['file_id']}.bin" for s in sources):
        raise SystemExit(f"unexpected sample files on disk: {on_disk}")
    total, hashes = 0, set()
    for src in sources:
        data = read_member(p["downloads"] / src["filename"], src)
        expect, _ = extract(data, src["file_id"], decode_mag_b)  # independent decoder
        sample = p["samples"] / f"{src['file_id']}.bin"
        raw = sample.read_bytes()
        if raw != bytes(expect):
            raise SystemExit(f"{sample.name}: bytes differ from independent re-derivation")
        rel = str(sample.relative_to(p["root"]))
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"{rel}: missing from index")
        vals = int8_values(raw)
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(raw),
            "value_count": len(raw), "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise SystemExit(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
        distinct = len(set(vals))
        if len(raw) < MIN_VALUES_PER_SAMPLE or distinct < MIN_DISTINCT_PER_SAMPLE:
            raise SystemExit(f"{rel}: degenerate sample n={len(raw)} distinct={distinct}")
        if not (-39 <= min(vals) and max(vals) <= 99):
            raise SystemExit(f"{rel}: values outside the decodable JMA range")
        h = want["sha256"]
        if h in hashes:
            raise SystemExit(f"{rel}: duplicate sample content")
        hashes.add(h)
        total += len(raw)
        print(f"verified {sample.name} values={len(raw)} distinct={distinct}")
    if len(rows) != len(sources):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(sources)}")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} "
                         f"!= realized {len(rows)}/{total}")
    print(f"verify ok samples={len(rows)} values={total} bytes={total}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["selftest", "validate", "build", "verify"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources")
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.command == "selftest":
        selftest()
    elif args.command == "validate":
        cmd_validate(args)
    elif args.command == "build":
        cmd_build(args)
    else:
        cmd_verify(args)
    return 0


if __name__ == "__main__":
    sys.exit(main())
