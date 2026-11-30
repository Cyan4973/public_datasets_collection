#!/usr/bin/env python3
"""Independent verifier for noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32.

Does not import the build module. Re-decodes every pinned .kmall file with a
separate reader (datagram walk over a memoryview, partition reassembly, and
strided array('f') field extraction from the sounding block instead of
per-sounding struct unpacking), applies the same missing-value policy, and
compares the result byte-for-byte with the emitted samples. Also checks the
index fields, per-sample statistics, physical plausibility, the ingest stats
and the manifest totals, and rejects constant or degenerate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "noaa_dcdb_rainier_em304_kmall_mrz_soundings_f32"
PART = 5 * 1024 * 1024

PRIMARY_FIELDS = {
    # series id: (byte offset in EMdgmMRZ_sounding, plausible open range)
    "em304_mrz_z_rerefpoint_m_f32": (96, (-100.0, 12000.0)),
    "em304_mrz_y_rerefpoint_m_f32": (100, (-20000.0, 20000.0)),
    "em304_mrz_two_way_travel_time_s_f32": (80, (0.0, 20.0)),
    "em304_mrz_reflectivity1_db_f32": (48, (-99.99, 80.0)),
}
AUX = "em304_mrz_valid_soundings_per_swath_u16"
MIN_DISTINCT = 100
MIN_VALUES = 1000


def fail(message: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {message}")


def s3_etag(path: Path) -> str:
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size <= PART:
            return hashlib.md5(handle.read()).hexdigest()
        parts = []
        while True:
            block = handle.read(PART)
            if not block:
                break
            parts.append(hashlib.md5(block).digest())
    return f"{hashlib.md5(b''.join(parts)).hexdigest()}-{len(parts)}"


def pinned_files(download_dir: Path, manifest: dict) -> list[tuple[str, int, str]]:
    notes = next(r["notes"] for r in manifest["resources"] if r["id"] == "richard2023l4_em304_kmall_files")
    table = re.findall(r"(\d{4}_\d{8}_\d{6}_S221_EM304_\d{3}\.kmall) (\d+) ([0-9a-f]{32}(?:-\d+)?)", notes)
    if len(table) != 22:
        fail(f"manifest resource notes list {len(table)} pinned files, expected 22")
    files = [(name, int(size), etag) for name, size, etag in table]
    files.sort(key=lambda item: item[0][5:20])
    return files


def ok_frame(view: memoryview, pos: int) -> int:
    total = len(view)
    if pos + 28 > total:
        return 0
    n = int.from_bytes(view[pos : pos + 4], "little")
    if n < 24 or pos + n > total:
        return 0
    tag = bytes(view[pos + 4 : pos + 8])
    if tag[:1] != b"#" or not all(c in b"0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" for c in tag[1:]):
        return 0
    if int.from_bytes(view[pos + n - 4 : pos + n], "little") != n:
        return 0
    return n


def decode(raw: bytes) -> dict:
    view = memoryview(raw)
    pos = 0
    skipped_events = 0
    skipped_bytes = 0
    out = {sid: array("f") for sid in PRIMARY_FIELDS}
    aux = array("H")
    main_total = 0
    kept_total = 0
    categories: dict[str, int] = {}
    parts_buffer: list[bytes] = []
    parts_expected = 0
    parts_time = None
    excess = 0
    short_swaths = 0
    short_soundings = 0
    valid_total = 0
    swaths = 0
    while pos < len(raw):
        n = ok_frame(view, pos)
        if not n:
            skipped_events += 1
            nxt = pos + 1
            while True:
                nxt = raw.find(b"#", nxt + 4)
                if nxt < 0 or ok_frame(view, nxt - 4):
                    break
            if nxt < 0:
                skipped_bytes += len(raw) - pos
                break
            skipped_bytes += nxt - 4 - pos
            pos = nxt - 4
            continue
        tag = bytes(view[pos + 4 : pos + 8])
        echo = int.from_bytes(view[pos + 10 : pos + 12], "little")
        if echo != 304:
            fail(f"echoSounderID {echo} at {pos}")
        if tag == b"#MRZ":
            if raw[pos + 8] != 3:
                fail(f"MRZ version {raw[pos + 8]} at {pos}")
            stamp = bytes(view[pos + 12 : pos + 20])
            count = int.from_bytes(view[pos + 20 : pos + 22], "little")
            number = int.from_bytes(view[pos + 22 : pos + 24], "little")
            if not parts_buffer:
                if number != 1 or count < 1:
                    fail(f"bad MRZ partition {number}/{count} at {pos}")
                parts_expected, parts_time = count, stamp
            elif count != parts_expected or stamp != parts_time or number != len(parts_buffer) + 1:
                fail(f"broken MRZ partition sequence at {pos}")
            parts_buffer.append(raw[pos + 24 : pos + n - 4])
            if len(parts_buffer) == parts_expected:
                body = b"".join(parts_buffer)
                parts_buffer = []
                swaths += 1
                kept, main, valid = take_swath(body, out, categories, pos)
                aux.append(kept)
                main_total += main
                kept_total += kept
                valid_total += valid
                if kept > valid:
                    excess += 1
                elif kept < valid:
                    short_swaths += 1
                    short_soundings += valid - kept
        elif parts_buffer:
            fail(f"partitioned MRZ interrupted at {pos}")
        pos += n
    if parts_buffer:
        fail("file ends inside partitioned MRZ")
    if skipped_events > 16 or skipped_bytes > max(0.001 * len(raw), 65536):
        fail(f"too much unframed data ({skipped_events} events, {skipped_bytes} bytes)")
    # same cross-check policy as the build: excess on <= 0.1 % of swaths,
    # total shortfall <= 1 % of sum(numSoundingsValidMain)
    if excess > 0.001 * swaths:
        fail(f"{excess} swaths keep more soundings than numSoundingsValidMain")
    if short_soundings > 0.01 * valid_total:
        fail(f"kept soundings fall {short_soundings} short of numSoundingsValidMain total {valid_total}")
    if sys.byteorder != "little":
        for arr in list(out.values()) + [aux]:
            arr.byteswap()
    return {
        "series": {sid: arr.tobytes() for sid, arr in out.items()},
        "aux": aux.tobytes(),
        "main": main_total,
        "kept": kept_total,
        "categories": categories,
        "swaths": swaths,
        "valid_check": (excess, short_swaths, short_soundings, valid_total),
        "unframed_events": skipped_events,
        "unframed_bytes": skipped_bytes,
    }


def u16(buf: bytes, off: int) -> int:
    return buf[off] | (buf[off + 1] << 8)


def take_swath(body: bytes, out: dict, categories: dict, where: int) -> tuple[int, int, int]:
    info = u16(body, 0)  # numBytesCmnPart
    n_info = u16(body, info)
    n_tx, n_btx = u16(body, info + 92), u16(body, info + 94)
    rx = info + n_info + n_tx * n_btx
    n_rx, n_max, n_valid, n_snd = (u16(body, rx + k) for k in (0, 2, 4, 6))
    n_extra, n_cls, n_bcls = (u16(body, rx + k) for k in (26, 28, 30))
    if n_snd < 120 or n_rx < 32:
        fail(f"bad sounding layout at {where}")
    start = rx + n_rx + n_cls * n_bcls
    block = body[start : start + (n_max + n_extra) * n_snd]
    if len(block) != (n_max + n_extra) * n_snd:
        fail(f"truncated sounding block at {where}")
    si = sum(u16(block, k * n_snd + 118) for k in range(n_max + n_extra))
    slack = len(body) - start - len(block) - 2 * si
    if not 0 <= slack <= 3:
        fail(f"MRZ length mismatch (slack {slack}) at {where}")
    det_type = block[3::n_snd]
    det_method = block[4::n_snd]
    keep = [k for k in range(n_max) if det_type[k] == 0 and det_method[k] in (1, 2)]
    for k in range(n_max + n_extra):
        label = f"{'main' if k < n_max else 'extra'}:type{det_type[k]}:method{det_method[k]}"
        categories[label] = categories.get(label, 0) + 1
    if n_snd % 4 == 0:
        floats = array("f")
        floats.frombytes(block[: n_max * n_snd])
        if sys.byteorder != "little":
            floats.byteswap()
        stride = n_snd // 4
        for sid, (offset, _range) in PRIMARY_FIELDS.items():
            column = floats[offset // 4 :: stride]
            out[sid].extend(column[k] for k in keep)
    else:
        for sid, (offset, _range) in PRIMARY_FIELDS.items():
            out[sid].extend(struct.unpack_from("<f", block, k * n_snd + offset)[0] for k in keep)
    return len(keep), n_max, n_valid


def stats(data: bytes) -> dict:
    values = array("f")
    values.frombytes(data)
    if sys.byteorder != "little":
        values.byteswap()
    return {
        "minimum": min(values),
        "maximum": max(values),
        "distinct_values": len(set(values)),
        "zero_count": values.count(0.0),
        "finite": all(math.isfinite(v) for v in values),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--download-dir", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--stats", type=Path, required=True)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    if manifest["dataset_id"] != DATASET_ID:
        fail("manifest dataset_id mismatch")
    series_meta = {s["id"]: s for s in manifest["series"]}
    if set(series_meta) != set(PRIMARY_FIELDS) | {AUX}:
        fail(f"manifest series {sorted(series_meta)} unexpected")
    files = pinned_files(args.download_dir, manifest)
    rows = [json.loads(line) for line in args.index.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_key = {(r["series_id"], r["source_file"]): r for r in rows}
    if len(by_key) != len(rows) or len(rows) != len(files) * (len(PRIMARY_FIELDS) + 1):
        fail(f"index has {len(rows)} rows (expected {len(files) * (len(PRIMARY_FIELDS) + 1)}, unique keys)")
    ingest = json.loads(args.stats.read_text(encoding="utf-8"))
    ingest_files = {f["source_file"]: f for f in ingest["files"]}
    totals = {sid: [0, 0] for sid in series_meta}
    hashes: set[str] = set()
    main_all = kept_all = 0
    for name, size, etag in files:
        path = args.download_dir / name
        if not path.is_file() or path.stat().st_size != size:
            fail(f"missing or wrong-size source {name}")
        if s3_etag(path) != etag:
            fail(f"ETag mismatch {name}")
        result = decode(path.read_bytes())
        if result["kept"] < MIN_VALUES:
            fail(f"{name}: only {result['kept']} kept soundings")
        report = ingest_files.get(name)
        if report is None:
            fail(f"{name} missing from ingest stats")
        if (report["main_soundings"], report["kept_soundings"], report["mrz_swaths"]) != (result["main"], result["kept"], result["swaths"]):
            fail(f"{name}: ingest counts differ from re-decode")
        if (report["valid_count_excess_swaths"], report["valid_count_shortfall_swaths"],
                report["valid_count_shortfall_soundings"], report["valid_main_total"]) != result["valid_check"]:
            fail(f"{name}: numSoundingsValidMain cross-check differs from re-decode")
        if report["sounding_categories"] != dict(sorted(result["categories"].items())):
            fail(f"{name}: sounding categories differ from re-decode")
        if sum(e["bytes"] for e in report["unframed_events"]) != result["unframed_bytes"]:
            fail(f"{name}: unframed byte accounting differs")
        main_all += result["main"]
        kept_all += result["kept"]
        stem = name.rsplit(".", 1)[0]
        outputs = dict(result["series"])
        outputs[AUX] = result["aux"]
        for sid, expected in outputs.items():
            row = by_key.get((sid, name))
            if row is None:
                fail(f"no index row for {sid} {name}")
            sample = args.data_root / row["sample_path"]
            if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{stem}.bin":
                fail(f"unexpected sample_path {row['sample_path']}")
            data = sample.read_bytes()
            if data != expected:
                fail(f"{sid} {name}: sample bytes differ from independent re-decode")
            digest = hashlib.sha256(data).hexdigest()
            if row["sha256"] != digest:
                fail(f"{sid} {name}: index sha256 mismatch")
            meta = series_meta[sid]
            width = meta["bit_width"]
            element = width // 8
            checks = {
                "dataset_id": DATASET_ID,
                "numeric_kind": meta["numeric_kind"],
                "bit_width": width,
                "endianness": "little",
                "element_size_bytes": element,
                "sample_size_bytes": len(data),
                "value_count": len(data) // element,
                "role": meta["role"],
                "natural_record_kind": meta["natural_record_kind"],
            }
            for key, value in checks.items():
                if row.get(key) != value:
                    fail(f"{sid} {name}: index {key}={row.get(key)!r} expected {value!r}")
            if sid in PRIMARY_FIELDS:
                if row.get("float_format") != "ieee754":
                    fail(f"{sid} {name}: float_format")
                if digest in hashes:
                    fail(f"{sid} {name}: duplicate payload")
                hashes.add(digest)
                st = stats(data)
                if not st["finite"]:
                    fail(f"{sid} {name}: non-finite values")
                low, high = PRIMARY_FIELDS[sid][1]
                if not (low < st["minimum"] and st["maximum"] < high):
                    fail(f"{sid} {name}: values outside plausible range {low}..{high}: {st['minimum']}..{st['maximum']}")
                if st["distinct_values"] < MIN_DISTINCT or st["maximum"] <= st["minimum"]:
                    fail(f"{sid} {name}: degenerate ({st})")
                for key in ("minimum", "maximum", "distinct_values", "zero_count"):
                    if row.get(key) != st[key]:
                        fail(f"{sid} {name}: index {key}={row.get(key)} recomputed {st[key]}")
                if row["value_count"] != result["kept"]:
                    fail(f"{sid} {name}: value_count != kept soundings")
            else:
                counts = array("H")
                counts.frombytes(data)
                if sys.byteorder != "little":
                    counts.byteswap()
                if sum(counts) != result["kept"] or len(counts) != result["swaths"]:
                    fail(f"{sid} {name}: per-swath counts inconsistent")
            totals[sid][0] += 1
            totals[sid][1] += len(data)
        print(f"{name}: ok swaths={result['swaths']} kept={result['kept']}/{result['main']} unframed={result['unframed_events']}", flush=True)
    for sid, meta in series_meta.items():
        count, size = totals[sid]
        if meta["sample_count"] != count or meta["total_size_bytes"] != size:
            fail(f"manifest {sid}: sample_count/total_size_bytes {meta['sample_count']}/{meta['total_size_bytes']} != realized {count}/{size}")
    primary_bytes = sum(totals[sid][1] for sid in PRIMARY_FIELDS)
    if primary_bytes > 1_000_000_000:
        fail(f"primary bytes {primary_bytes} exceed 1e9")
    if (ingest["main_soundings"], ingest["kept_soundings"]) != (main_all, kept_all):
        fail("ingest totals differ")
    print(
        f"verify ok: {len(files)} files, {kept_all}/{main_all} main soundings kept "
        f"(dropped {1 - kept_all / main_all:.4%}), primary bytes {primary_bytes}"
    )


if __name__ == "__main__":
    main()
