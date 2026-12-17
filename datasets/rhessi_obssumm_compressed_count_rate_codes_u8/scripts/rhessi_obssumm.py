#!/usr/bin/env python3
"""RHESSI observing-summary compressed count-rate codes: validate / build / verify / selftest.

Pure standard library. Input: byte-range prefixes (bytes 0-262143) of daily
`hsi_obssumm_YYYYMMDD_NNN.fits` files. The FITS walk parses 2880-byte header
blocks, locates EXTNAME='HSI_OBSSUMMRATEINFO' (checks N_TIME_INTV, TIME_INTV,
N_ENERGY_BANDS, ENERGY_EDGES, UT_REF) and EXTNAME='HSI_OBSSUMMRATEDATA'
(BINTABLE, NAXIS1=9, NAXIS2=21600, TFORM1='9B', TTYPE1='COUNTRATE'), and
requires the rate table to end inside the fetched prefix. The 21600x9 row-major
uint8 table is de-interleaved per energy band with data[band::9]; bytes are
emitted unchanged (native on-board compressed codes, not decompressed).
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import hashlib
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "rhessi_obssumm_compressed_count_rate_codes_u8"
RANGE_BYTES = 262144
N_TIME = 21600
TIME_INTV = 4.0
N_BANDS = 9
EDGES = (3.0, 6.0, 12.0, 25.0, 50.0, 100.0, 300.0, 800.0, 7000.0, 15000.0)
EPOCH = dt.datetime(1979, 1, 1)
MODE_SHARE_MAX = 0.80  # drop a day/band whose most common code covers >= 80%

# series id -> (energy low keV, energy high keV)
SERIES = {
    "rhessi_obssumm_rate_code_6_12kev_u8": (6.0, 12.0),
    "rhessi_obssumm_rate_code_50_100kev_u8": (50.0, 100.0),
}


class FitsError(ValueError):
    pass


def _header(buf: bytes, offset: int) -> tuple[dict[str, str], int]:
    cards: dict[str, str] = {}
    pos = offset
    while True:
        block = buf[pos : pos + 2880]
        if len(block) < 2880:
            raise FitsError(f"truncated FITS header at byte {pos}")
        pos += 2880
        for i in range(36):
            card = block[i * 80 : (i + 1) * 80]
            try:
                text = card.decode("ascii")
            except UnicodeDecodeError as exc:
                raise FitsError(f"non-ASCII header card at byte {pos - 2880 + i * 80}") from exc
            key = text[:8].strip()
            if key == "END" and not text[8:].strip():
                return cards, pos
            if text[8:10] == "= ":
                raw = text[10:].lstrip()
                if raw.startswith("'"):
                    body = raw[1:]
                    end = body.find("'")
                    if end < 0:
                        raise FitsError(f"unterminated string in card {key}")
                    value = body[:end].rstrip()
                else:
                    value = raw.split("/")[0].strip()
                cards[key] = value


def hdus(buf: bytes):
    """Yield (index, cards, data_offset, data_size) for every HDU whose header is in buf."""
    offset = 0
    index = 0
    while offset < len(buf):
        cards, data_offset = _header(buf, offset)
        if index == 0 and cards.get("SIMPLE") != "T":
            raise FitsError("missing SIMPLE = T primary header")
        if index > 0 and cards.get("XTENSION") is None:
            raise FitsError(f"HDU {index} has no XTENSION card")
        naxis = int(cards.get("NAXIS", "0"))
        size = 0
        if naxis:
            size = abs(int(cards["BITPIX"])) // 8
            for axis in range(1, naxis + 1):
                size *= int(cards[f"NAXIS{axis}"])
        size = (size + int(cards.get("PCOUNT", "0"))) * int(cards.get("GCOUNT", "1"))
        yield index, cards, data_offset, size
        offset = data_offset + (size + 2879) // 2880 * 2880
        index += 1


def parse_day(buf: bytes, day: str) -> bytes:
    """Validate one range prefix and return the raw 21600*9 COUNTRATE bytes."""
    if len(buf) != RANGE_BYTES:
        raise FitsError(f"range prefix has {len(buf)} bytes, expected {RANGE_BYTES}")
    info = None
    data = None
    primary_ok = False
    for index, cards, data_offset, size in hdus(buf):
        if index == 0:
            if cards.get("TELESCOP") != "HESSI":
                raise FitsError(f"TELESCOP={cards.get('TELESCOP')!r}, expected 'HESSI'")
            want = f"{day[:4]}-{day[4:6]}-{day[6:]}T00:00:00.000"
            if cards.get("DATE_OBS") != want:
                raise FitsError(f"DATE_OBS={cards.get('DATE_OBS')!r}, expected {want!r}")
            primary_ok = True
            continue
        name = cards.get("EXTNAME")
        if name == "HSI_OBSSUMMRATEINFO":
            expect = {"XTENSION": "BINTABLE", "NAXIS1": "876", "NAXIS2": "1", "TFIELDS": "8",
                      "TTYPE1": "UT_REF", "TFORM1": "1D", "TTYPE3": "N_TIME_INTV", "TFORM3": "1J",
                      "TTYPE4": "TIME_INTV", "TFORM4": "1E", "TTYPE5": "N_ENERGY_BANDS", "TFORM5": "1I",
                      "TTYPE6": "ENERGY_EDGES", "TFORM6": "10E"}
            for key, value in expect.items():
                if cards.get(key) != value:
                    raise FitsError(f"RATEINFO {key}={cards.get(key)!r}, expected {value!r}")
            if data_offset + size > len(buf):
                raise FitsError("RATEINFO row is outside the fetched range")
            row = buf[data_offset : data_offset + 876]
            (ut_ref,) = struct.unpack(">d", row[0:8])
            (n_time,) = struct.unpack(">i", row[26:30])
            (time_intv,) = struct.unpack(">f", row[30:34])
            (n_bands,) = struct.unpack(">h", row[34:36])
            edges = struct.unpack(">10f", row[36:76])
            info = (ut_ref, n_time, time_intv, n_bands, edges)
        elif name == "HSI_OBSSUMMRATEDATA":
            expect = {"XTENSION": "BINTABLE", "BITPIX": "8", "NAXIS": "2", "NAXIS1": str(N_BANDS),
                      "NAXIS2": str(N_TIME), "PCOUNT": "0", "TFIELDS": "1", "TFORM1": "9B",
                      "TTYPE1": "COUNTRATE"}
            for key, value in expect.items():
                if cards.get(key) != value:
                    raise FitsError(f"RATEDATA {key}={cards.get(key)!r}, expected {value!r}")
            if size != N_TIME * N_BANDS:
                raise FitsError(f"RATEDATA size {size}")
            if data_offset + size > len(buf):
                raise FitsError(f"RATEDATA ends at {data_offset + size}, beyond fetched {len(buf)}")
            data = buf[data_offset : data_offset + size]
            break
    if not primary_ok:
        raise FitsError("no primary header")
    if info is None:
        raise FitsError("HSI_OBSSUMMRATEINFO not found before HSI_OBSSUMMRATEDATA")
    if data is None:
        raise FitsError("HSI_OBSSUMMRATEDATA not found inside the fetched range")
    ut_ref, n_time, time_intv, n_bands, edges = info
    expected_ut = (dt.datetime.strptime(day, "%Y%m%d") - EPOCH).total_seconds()
    if abs(ut_ref - expected_ut) > 0.5:
        raise FitsError(f"UT_REF={ut_ref} does not match day start {expected_ut}")
    if n_time != N_TIME or time_intv != TIME_INTV or n_bands != N_BANDS:
        raise FitsError(f"RATEINFO N_TIME_INTV={n_time} TIME_INTV={time_intv} N_ENERGY_BANDS={n_bands}")
    if tuple(round(e, 3) for e in edges) != EDGES:
        raise FitsError(f"ENERGY_EDGES changed: {edges}")
    return data


def band_index(low: float, high: float) -> int:
    """Resolve band index from the asserted ENERGY_EDGES rather than assuming it."""
    for band in range(N_BANDS):
        if EDGES[band] == low and EDGES[band + 1] == high:
            return band
    raise FitsError(f"no band {low}-{high} keV in ENERGY_EDGES")


def degenerate(codes: bytes) -> tuple[bool, float, float]:
    counts = collections.Counter(codes)
    mode_share = counts.most_common(1)[0][1] / len(codes)
    zero_share = counts.get(0, 0) / len(codes)
    return (mode_share >= MODE_SHARE_MAX or len(counts) < 2), mode_share, zero_share


def read_files_tsv(path: Path) -> list[tuple[str, str]]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            day, name, _version = line.split("\t")
            rows.append((day, name))
    return rows


def range_path(downloads: Path, name: str) -> Path:
    return downloads / "ranges" / f"{name}.r0-{RANGE_BYTES - 1}"


def cmd_validate(args) -> int:
    downloads = Path(args.downloads)
    bad = []
    lines = []
    for day, name in read_files_tsv(Path(args.files)):
        path = range_path(downloads, name)
        try:
            buf = path.read_bytes()
            parse_day(buf, day)
        except (OSError, FitsError, ValueError, KeyError) as exc:
            bad.append(f"{name}: {exc}")
            if args.delete_invalid and path.exists():
                path.unlink()
            continue
        lines.append(f"{hashlib.sha256(buf).hexdigest()}  {path.name}")
    if args.sha_out:
        Path(args.sha_out).write_text("\n".join(lines) + "\n", encoding="utf-8")
    for item in bad[:50]:
        print(f"INVALID {item}", file=sys.stderr)
    print(f"validate files={len(lines) + len(bad)} valid={len(lines)} invalid={len(bad)}")
    return 1 if bad else 0


def derive(files: Path, downloads: Path):
    """Shared deterministic derivation: yields (series_id, day, codes, keep, mode_share, zero_share)."""
    bands = {sid: band_index(lo, hi) for sid, (lo, hi) in SERIES.items()}
    for day, name in read_files_tsv(files):
        data = parse_day(range_path(downloads, name).read_bytes(), day)
        for sid, band in bands.items():
            codes = data[band::N_BANDS]
            if len(codes) != N_TIME:
                raise FitsError("de-interleave length mismatch")
            bad, mode_share, zero_share = degenerate(codes)
            yield sid, day, name, codes, not bad, mode_share, zero_share


def index_row(sid: str, rel: str, size: int) -> dict:
    return {
        "dataset_id": DATASET_ID, "series_id": sid, "sample_path": rel,
        "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
        "element_size_bytes": 1, "sample_size_bytes": size, "value_count": size,
    }


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    samples = data_root / "samples" / DATASET_ID
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    if samples.exists():
        for old in samples.glob("*/*.bin"):
            old.unlink()
    index.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    stats = {sid: {"kept": 0, "dropped": [], "bytes": 0, "min": 255, "max": 0} for sid in SERIES}
    rows = []
    for sid, day, name, codes, keep, mode_share, zero_share in derive(Path(args.files), Path(args.downloads)):
        st = stats[sid]
        if not keep:
            st["dropped"].append({"day": day, "file": name, "mode_share": round(mode_share, 4), "zero_share": round(zero_share, 4)})
            continue
        out = samples / sid / f"{day}.bin"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(codes)
        rel = out.relative_to(data_root).as_posix()
        rows.append(index_row(sid, rel, len(codes)))
        st["kept"] += 1
        st["bytes"] += len(codes)
        st["min"] = min(st["min"], min(codes))
        st["max"] = max(st["max"], max(codes))
    with index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    summary = {sid: {"kept": st["kept"], "dropped": len(st["dropped"]), "bytes": st["bytes"],
                     "min": st["min"], "max": st["max"]} for sid, st in stats.items()}
    stats_path.write_text(json.dumps({"summary": summary, "detail": stats}, indent=1), encoding="utf-8")
    for sid, s in summary.items():
        print(f"series={sid} kept={s['kept']} dropped={s['dropped']} bytes={s['bytes']} min={s['min']} max={s['max']}")
    print(f"total_samples={len(rows)} total_bytes={sum(r['sample_size_bytes'] for r in rows)}")
    return 0


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    samples = data_root / "samples" / DATASET_ID
    index = data_root / "index" / DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads(Path(args.manifest).read_text(encoding="utf-8"))
    errors: list[str] = []
    rows = [json.loads(line) for line in index.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {row["sample_path"]: row for row in rows}
    if len(by_path) != len(rows):
        errors.append("duplicate sample_path in index")
    expected_paths = set()
    per_series = collections.Counter()
    per_bytes = collections.Counter()
    dropped = collections.Counter()
    for sid, day, name, codes, keep, mode_share, zero_share in derive(Path(args.files), Path(args.downloads)):
        rel = f"samples/{DATASET_ID}/{sid}/{day}.bin"
        path = data_root / rel
        if not keep:
            dropped[sid] += 1
            if path.exists() or rel in by_path:
                errors.append(f"degenerate day present: {rel} mode_share={mode_share:.3f}")
            continue
        expected_paths.add(rel)
        if not path.is_file():
            errors.append(f"missing sample {rel}")
            continue
        stored = path.read_bytes()
        if stored != codes:
            errors.append(f"byte mismatch {rel}")
        if len(set(stored)) < 2:
            errors.append(f"constant sample {rel}")
        row = by_path.get(rel)
        if row != index_row(sid, rel, N_TIME):
            errors.append(f"index row mismatch {rel}: {row}")
        per_series[sid] += 1
        per_bytes[sid] += len(stored)
    on_disk = {p.relative_to(data_root).as_posix() for p in samples.glob("*/*.bin")}
    if on_disk != expected_paths:
        errors.append(f"unexpected/missing files on disk: extra={len(on_disk - expected_paths)} missing={len(expected_paths - on_disk)}")
    if set(by_path) != expected_paths:
        errors.append("index paths differ from re-derived sample set")
    declared = {s["id"]: s for s in manifest.get("series", [])}
    if set(declared) != set(SERIES):
        errors.append(f"manifest series {sorted(declared)} != {sorted(SERIES)}")
    for sid in SERIES:
        s = declared.get(sid, {})
        if per_series[sid] < 20:
            errors.append(f"{sid}: only {per_series[sid]} samples")
        if s.get("sample_count") != per_series[sid] or s.get("total_size_bytes") != per_bytes[sid]:
            errors.append(f"{sid}: manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} != realized {per_series[sid]}/{per_bytes[sid]}")
        print(f"series={sid} samples={per_series[sid]} bytes={per_bytes[sid]} dropped_degenerate={dropped[sid]}")
    for err in errors[:50]:
        print(f"ERROR {err}", file=sys.stderr)
    if errors:
        print(f"verify FAILED errors={len(errors)}", file=sys.stderr)
        return 1
    print("verify ok")
    return 0


def _synthetic(day: str, edges=EDGES, naxis2=N_TIME, rate_pad_hdus=6) -> tuple[bytes, bytes]:
    """Synthetic FITS prefix shaped like an obssumm file (for parser self-test)."""
    def header(cards: list[tuple[str, str]]) -> bytes:
        text = ""
        for key, value in cards:
            text += f"{key:<8}= {value:>20}".ljust(80) if not value.startswith("'") else f"{key:<8}= {value:<20}".ljust(80)
        text += "END".ljust(80)
        text = text.ljust((len(text) + 2879) // 2880 * 2880)
        return text.encode("ascii")

    def pad(blob: bytes) -> bytes:
        return blob + b"\0" * ((-len(blob)) % 2880)

    iso = f"'{day[:4]}-{day[4:6]}-{day[6:]}T00:00:00.000'"
    out = header([("SIMPLE", "T"), ("BITPIX", "8"), ("NAXIS", "0"), ("EXTEND", "T"),
                  ("TELESCOP", "'HESSI   '"), ("DATE_OBS", iso)])
    for k in range(rate_pad_hdus - 2):
        out += header([("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "10"),
                       ("NAXIS2", "1"), ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "1"),
                       ("EXTNAME", f"'DUMMY{k}'")])
        out += pad(bytes(range(10)))
    ut = (dt.datetime.strptime(day, "%Y%m%d") - EPOCH).total_seconds()
    row = struct.pack(">d", ut) + b"\0" * 18 + struct.pack(">i", N_TIME) + struct.pack(">f", TIME_INTV)
    row += struct.pack(">h", N_BANDS) + struct.pack(">10f", *edges)
    row = row.ljust(876, b" ")
    out += header([("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "876"),
                   ("NAXIS2", "1"), ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "8"),
                   ("TFORM1", "'1D      '"), ("TTYPE1", "'UT_REF  '"), ("TFORM3", "'1J      '"),
                   ("TTYPE3", "'N_TIME_INTV'"), ("TFORM4", "'1E      '"), ("TTYPE4", "'TIME_INTV'"),
                   ("TFORM5", "'1I      '"), ("TTYPE5", "'N_ENERGY_BANDS'"), ("TFORM6", "'10E     '"),
                   ("TTYPE6", "'ENERGY_EDGES'"), ("EXTNAME", "'HSI_OBSSUMMRATEINFO'")])
    out += pad(row)
    table = bytes((t * 7 + b * 31) % 200 for t in range(naxis2) for b in range(N_BANDS))
    out += header([("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "9"),
                   ("NAXIS2", str(naxis2)), ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "1"),
                   ("TFORM1", "'9B      '"), ("TTYPE1", "'COUNTRATE'"), ("EXTNAME", "'HSI_OBSSUMMRATEDATA'")])
    out += pad(table)
    out += header([("XTENSION", "'BINTABLE'"), ("BITPIX", "8"), ("NAXIS", "2"), ("NAXIS1", "2"),
                   ("NAXIS2", "21600"), ("PCOUNT", "0"), ("GCOUNT", "1"), ("TFIELDS", "1"),
                   ("EXTNAME", "'HSI_MODVARIANCEDATA'")])
    out = (out + b"\x55" * RANGE_BYTES)[:RANGE_BYTES]
    return out, table


def cmd_selftest(_args) -> int:
    day = "20120615"
    buf, table = _synthetic(day)
    data = parse_day(buf, day)
    assert data == table, "table bytes differ"
    b1, b4 = band_index(6.0, 12.0), band_index(50.0, 100.0)
    assert (b1, b4) == (1, 4), (b1, b4)
    assert data[b1::9] == bytes((t * 7 + 31) % 200 for t in range(N_TIME))
    assert data[b4::9] == bytes((t * 7 + 124) % 200 for t in range(N_TIME))
    failures = 0
    for label, (bad, bad_day) in {
        "wrong_day": (_synthetic(day)[0], "20120616"),
        "wrong_edges": (_synthetic(day, edges=EDGES[:-1] + (20000.0,))[0], day),
        "wrong_naxis2": (_synthetic(day, naxis2=21599)[0], day),
        "rate_beyond_range": (_synthetic(day, rate_pad_hdus=80)[0], day),
        "short": (buf[:-1], day),
    }.items():
        try:
            parse_day(bad, bad_day)
        except FitsError:
            failures += 1
        else:
            raise AssertionError(f"selftest case {label} was accepted")
    assert degenerate(bytes(21600))[0]
    assert degenerate(bytes([0] * 17280 + [5] * 4320))[0]
    assert not degenerate(bytes([0] * 17279 + [5] * 4321))[0]
    print(f"selftest ok (rejection cases={failures})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("validate")
    p.add_argument("--files", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--sha-out")
    p.add_argument("--delete-invalid", action="store_true")
    p.set_defaults(func=cmd_validate)
    for name, func in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--files", required=True)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        p.add_argument("--manifest", required=name == "verify")
        p.set_defaults(func=func)
    p = sub.add_parser("selftest")
    p.set_defaults(func=cmd_selftest)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
