#!/usr/bin/env python3
"""Build / verify NASA PCoE IGBT aging collector-emitter voltage transients.

Source: IGBTAgingData_04022009.zip (data.nasa.gov legacy docs). The ten MAT v5
files under ``Thermal Overstress Aging with Square Signal at gate and SMU
data/Aging Data/Device N/`` each hold one struct variable ``measurement``
whose field ``transient`` is a 1xN struct array; every element is one
oscilloscope capture with ``timeDomain.dt`` and four 1x125000 miDOUBLE
channels. Only ``timeDomain.collectorEmitterVoltage`` is emitted, bit-exact,
one little-endian float64 file per capture.

Selection (identical in build and verify):
  * shape 1x125000, real miDOUBLE storage, timeDomain.dt == 1.6e-08 exactly (the dominant time base)
  * all values finite
  * not degenerate: >= MIN_DISTINCT distinct values and the most common value
    covers <= MAX_TOP_SHARE of the capture
Anything else is excluded with a counted reason; nothing is imputed.
"""

from __future__ import annotations

import argparse
import array
import collections
import hashlib
import json
import math
import os
import re
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import matv5  # noqa: E402

DATASET_ID = "nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64"
SERIES_ID = "igbt_collector_emitter_voltage_f64"
PREFIX = ("IGBTAgingData_04022009/Data/Thermal Overstress Aging with Square Signal "
          "at gate and SMU data/Aging Data/")
# (member suffix under PREFIX, compressed size, uncompressed size, CRC32)
MEMBERS = [
    ("Device 2/Device2  1.mat", 22760586, 24372269, 0xC3FAA30A),
    ("Device 2/Device2b  1.mat", 13439589, 14491707, 0xE457EB00),
    ("Device 2/Device2check  1.mat", 1049930, 1090971, 0x885337AC),
    ("Device 3/Device3  1.mat", 20624909, 22096794, 0x9ABF2CAA),
    ("Device 3/Device3b  1.mat", 11580350, 12345183, 0xC264088C),
    ("Device 3/Device3check  1.mat", 740199, 776144, 0x3A5EFEFC),
    ("Device 4/Device4  1.mat", 22958776, 24579749, 0x23242CA6),
    ("Device 4/Device4b  1.mat", 30086076, 32352265, 0xE2A2A252),
    ("Device 5/Device5  1.mat", 21927951, 23445332, 0x549FABCD),
    ("Device 5/Device5check  1.mat", 667239, 703281, 0xE30542BB),
]
CAPTURE_LEN = 125000
DT_SECONDS = 1.6e-08
MIN_DISTINCT = 8
MAX_TOP_SHARE = 0.90
MAX_PRIMARY_BYTES = 1_000_000_000


def member_slug(suffix: str) -> tuple[str, str]:
    device = suffix.split("/", 1)[0].replace(" ", "").lower()  # device2
    stem = Path(suffix).stem  # "Device2b  1"
    return device, re.sub(r"\s+", "_", stem.strip().lower())  # device2b_1


def judge_capture(td: dict) -> tuple[str | None, bytes | None, dict]:
    """Return (exclusion_reason or None, raw LE float64 bytes, stats)."""
    dt_node = td.get("dt")
    vce = td.get("collectorEmitterVoltage")
    if not isinstance(vce, dict) or not vce.get("__numeric__"):
        return "missing_collectorEmitterVoltage", None, {}
    if not isinstance(dt_node, dict) or dt_node.get("real") is None:
        return "missing_dt", None, {}
    dt = matv5.decode_values(dt_node["mtype"], dt_node["real"])
    if len(dt) != 1:
        return "bad_dt_shape", None, {}
    dt = float(dt[0])
    if vce["cls"] != matv5.MX_DOUBLE or vce["complex"]:
        return "not_real_double_class", None, {"dt": dt}
    if tuple(vce["dims"]) != (1, CAPTURE_LEN):
        return "length_not_125000", None, {"dt": dt}
    if vce["mtype"] != matv5.MI_DOUBLE or vce["real"] is None:
        return "storage_not_miDOUBLE", None, {"dt": dt}
    if dt != DT_SECONDS:
        return "dt_not_16ns", None, {"dt": dt}
    raw = vce["real"]
    if len(raw) != CAPTURE_LEN * 8:
        return "payload_size_mismatch", None, {"dt": dt}
    stats = value_stats(raw)
    stats["dt"] = dt
    if not stats["finite"]:
        return "non_finite_values", None, stats
    if stats["distinct_values"] < MIN_DISTINCT or stats["top_value_share"] > MAX_TOP_SHARE:
        return "degenerate_capture", None, stats
    return None, raw, stats


def value_stats(raw: bytes) -> dict:
    vals = array.array("d")
    vals.frombytes(raw)
    if sys.byteorder != "little":
        vals.byteswap()
    finite = all(math.isfinite(v) for v in vals)
    counts = collections.Counter(vals)
    top = counts.most_common(1)[0][1]
    return {
        "finite": finite,
        "distinct_values": len(counts),
        "top_value_share": top / len(vals),
        "min": min(vals) if finite else None,
        "max": max(vals) if finite else None,
    }


def iter_captures(zip_path: Path):
    """Yield (member_suffix, transient_index, transient_count, date, reason, raw, stats)."""
    with zipfile.ZipFile(zip_path) as zf:
        infos = {i.filename: i for i in zf.infolist()}
        for suffix, csize, usize, crc in MEMBERS:
            info = infos.get(PREFIX + suffix)
            if info is None:
                raise SystemExit(f"missing zip member: {suffix}")
            if (info.compress_size, info.file_size, info.CRC) != (csize, usize, crc):
                raise SystemExit(f"zip member metadata changed: {suffix}")
            pending: list = []

            def visit(path, e, count, fields, _pending=pending):
                if len(path) == 1 and path[0][1] == "transient":
                    tdn = fields.get("timeDomain")
                    if not (isinstance(tdn, dict) and tdn.get("__struct__") and len(tdn["elems"]) == 1):
                        _pending.append((e, count, None, "bad_timeDomain", None, {}))
                        return
                    td = tdn["elems"][0]
                    reason, raw, stats = judge_capture(td)
                    date = fields.get("date") if isinstance(fields.get("date"), str) else None
                    _pending.append((e, count, date, reason, raw, stats))
                    # Free the big arrays as soon as they are judged.
                    for key in list(td):
                        if isinstance(td[key], dict) and td[key].get("__numeric__"):
                            td[key]["real"] = None

            def want(path, cls, dims):
                return (len(path) == 3 and path[0][1] == "transient"
                        and path[1][1] == "timeDomain" and path[2][1] == "collectorEmitterVoltage")

            with zf.open(info) as fh:
                gen = matv5.iter_variables(fh, visit=visit, want_numeric=want)
                variables = 0
                while True:
                    try:
                        var = next(gen)
                    except StopIteration:
                        break
                    variables += 1
                    if not (isinstance(var, dict) and var.get("__struct__") and var["name"] == "measurement"):
                        raise SystemExit(f"{suffix}: unexpected top-level variable {var.get('name') if isinstance(var, dict) else var!r}")
                    tr = var["elems"][0].get("transient")
                    if not (isinstance(tr, dict) and tr.get("__struct__")):
                        raise SystemExit(f"{suffix}: measurement.transient is not a struct array")
                    if len(tr["elems"]) != len(pending):
                        raise SystemExit(f"{suffix}: transient count mismatch")
                    while pending:
                        e, count, date, reason, raw, stats = pending.pop(0)
                        yield suffix, e, count, date, reason, raw, stats
                if variables != 1:
                    raise SystemExit(f"{suffix}: expected exactly one variable, found {variables}")


def sample_rel(suffix: str, e: int) -> str:
    _, slug = member_slug(suffix)
    return f"samples/{DATASET_ID}/{SERIES_ID}/{slug}_transient{e:03d}.bin"


def index_row(suffix, e, date, stats, digest) -> dict:
    device, slug = member_slug(suffix)
    return {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_path": sample_rel(suffix, e),
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": CAPTURE_LEN * 8,
        "value_count": CAPTURE_LEN,
        "role": "primary",
        "device": device,
        "source_member": PREFIX + suffix,
        "transient_index": e,
        "capture_date": date,
        "dt_seconds": stats["dt"],
        "distinct_values": stats["distinct_values"],
        "top_value_share": round(stats["top_value_share"], 6),
        "min": stats["min"],
        "max": stats["max"],
        "sha256": digest,
    }


def cmd_build(args) -> int:
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "ingest_stats.json"
    for p in (out_dir, index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    rows = []
    per_member = {}
    reasons = collections.Counter()
    total_bytes = 0
    kept_digests = {}
    for suffix, e, count, date, reason, raw, stats in iter_captures(Path(args.source)):
        m = per_member.setdefault(suffix, {"transients": count, "kept": 0, "excluded": collections.Counter()})
        digest = hashlib.sha256(raw).hexdigest() if reason is None else None
        if digest is not None and digest in kept_digests:
            # The source sometimes stores the same scope buffer twice in a row; keep the first.
            reason = "duplicate_of_earlier_capture"
            stats = dict(stats, duplicate_of=kept_digests[digest])
        if reason is not None:
            reasons[reason] += 1
            m["excluded"][reason] += 1
            print(f"exclude member={suffix!r} transient={e} reason={reason} dt={stats.get('dt')}"
                  f" distinct={stats.get('distinct_values')} top_share={stats.get('top_value_share')}"
                  f" duplicate_of={stats.get('duplicate_of')}")
            continue
        rel = sample_rel(suffix, e)
        kept_digests[digest] = rel
        tmp = data_root / (rel + ".part")
        tmp.write_bytes(raw)
        os.replace(tmp, data_root / rel)
        rows.append(index_row(suffix, e, date, stats, digest))
        m["kept"] += 1
        total_bytes += len(raw)
        if total_bytes > MAX_PRIMARY_BYTES:
            raise SystemExit("primary output would exceed 1,000,000,000 bytes")
    if not rows:
        raise SystemExit("no captures kept")
    with open(str(index_path) + ".part", "w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(str(index_path) + ".part", index_path)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": total_bytes,
        "value_count": len(rows) * CAPTURE_LEN,
        "transients_seen": sum(m["transients"] for m in per_member.values()),
        "excluded": dict(reasons),
        "per_member": {k: {"transients": v["transients"], "kept": v["kept"], "excluded": dict(v["excluded"])}
                       for k, v in per_member.items()},
        "per_device_kept": dict(collections.Counter(r["device"] for r in rows)),
        "distinct_values_range": [min(r["distinct_values"] for r in rows), max(r["distinct_values"] for r in rows)],
        "value_range": [min(r["min"] for r in rows), max(r["max"] for r in rows)],
    }
    stats_path.write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


def parse_manifest_series(manifest: Path) -> dict:
    import tomllib
    data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    series = [s for s in data["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(data["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    return series[0]


def cmd_verify(args) -> int:
    data_root = Path(args.data_root)
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        raise SystemExit("duplicate sample_path in index")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in out_dir.iterdir()}
    if on_disk != set(by_path):
        raise SystemExit(f"sample files and index disagree: extra={sorted(on_disk - set(by_path))[:5]} "
                         f"missing={sorted(set(by_path) - on_disk)[:5]}")
    # Independent re-derivation from the source archive.
    expected = []
    seen_digests = {}
    source_digests = set()
    duplicates_skipped = 0
    for suffix, e, count, date, reason, raw, stats in iter_captures(Path(args.source)):
        if reason is not None:
            continue
        src_digest = hashlib.sha256(raw).hexdigest()
        if src_digest in source_digests:
            duplicates_skipped += 1
            continue
        source_digests.add(src_digest)
        rel = sample_rel(suffix, e)
        expected.append(rel)
        row = by_path.get(rel)
        if row is None:
            raise SystemExit(f"selected capture missing from index: {rel}")
        want = index_row(suffix, e, date, stats, hashlib.sha256(raw).hexdigest())
        for key, value in want.items():
            if row.get(key) != value:
                raise SystemExit(f"{rel}: index field {key} = {row.get(key)!r}, expected {value!r}")
        disk = (data_root / rel).read_bytes()
        if disk != raw:
            raise SystemExit(f"{rel}: sample bytes differ from source collectorEmitterVoltage")
        # Re-check the degeneracy / finiteness policy on the stored bytes.
        st = value_stats(disk)
        if (not st["finite"] or st["distinct_values"] < MIN_DISTINCT
                or st["top_value_share"] > MAX_TOP_SHARE):
            raise SystemExit(f"{rel}: stored capture violates the non-degeneracy policy")
        if st["min"] != row["min"] or st["max"] != row["max"]:
            raise SystemExit(f"{rel}: stored min/max differ from index")
        if row["sha256"] in seen_digests:
            raise SystemExit(f"{rel}: byte-identical duplicate of {seen_digests[row['sha256']]}")
        seen_digests[row["sha256"]] = rel
    if expected != [r["sample_path"] for r in rows]:
        raise SystemExit("index order or membership differs from re-derived selection")
    total = sum(r["sample_size_bytes"] for r in rows)
    values = sum(r["value_count"] for r in rows)
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2]
    if values < 10_000 and total < 100_000:
        raise SystemExit("below aggregate floor")
    if median < 1000:
        raise SystemExit("below median-sample floor")
    if total > MAX_PRIMARY_BYTES:
        raise SystemExit("primary output above 1 GB cap")
    if len(rows) > 1 and len({r["min"] for r in rows}) == 1 and len({r["max"] for r in rows}) == 1:
        raise SystemExit("all captures share identical range: structurally degenerate")
    series = parse_manifest_series(Path(args.manifest))
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total:
        raise SystemExit(f"manifest sample_count/total_size_bytes ({series['sample_count']}, "
                         f"{series['total_size_bytes']}) != realized ({len(rows)}, {total})")
    print(f"verify ok samples={len(rows)} values={values} bytes={total} median_values={median} "
          f"source_duplicates_skipped={duplicates_skipped} "
          f"devices={dict(collections.Counter(r['device'] for r in rows))}")
    return 0


def cmd_validate_zip(args) -> int:
    """Semantic check of the downloaded archive: pinned members, CRC32, MAT headers."""
    with zipfile.ZipFile(args.source) as zf:
        infos = {i.filename: i for i in zf.infolist()}
        if len(infos) != 258:
            raise SystemExit(f"unexpected zip entry count {len(infos)} (expected 258)")
        for suffix, csize, usize, crc in MEMBERS:
            info = infos.get(PREFIX + suffix)
            if info is None or (info.compress_size, info.file_size, info.CRC) != (csize, usize, crc):
                raise SystemExit(f"pinned member missing or changed: {suffix}")
            got = 0
            crc_now = 0
            with zf.open(info) as fh:  # zipfile raises BadZipFile on CRC mismatch at EOF
                head = fh.read(128)
                if not head.startswith(b"MATLAB 5.0 MAT-file") or head[126:128] != b"IM":
                    raise SystemExit(f"{suffix}: not a little-endian MAT v5 file")
                crc_now = zlib.crc32(head)
                got = len(head)
                while chunk := fh.read(1 << 22):
                    crc_now = zlib.crc32(chunk, crc_now)
                    got += len(chunk)
            if got != usize or crc_now != crc:
                raise SystemExit(f"{suffix}: inflated size/CRC mismatch")
            print(f"member_ok {suffix} bytes={usize} crc32={crc:08x}")
    print(f"zip_validation=ok members={len(MEMBERS)}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["build", "verify", "validate-zip"])
    ap.add_argument("--source", required=True)
    ap.add_argument("--data-root")
    ap.add_argument("--manifest")
    args = ap.parse_args()
    if args.command == "validate-zip":
        return cmd_validate_zip(args)
    if not args.data_root:
        ap.error("--data-root is required")
    return cmd_build(args) if args.command == "build" else cmd_verify(args)


if __name__ == "__main__":
    raise SystemExit(main())
