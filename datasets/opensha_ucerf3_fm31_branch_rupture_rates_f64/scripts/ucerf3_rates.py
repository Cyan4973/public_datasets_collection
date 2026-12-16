#!/usr/bin/env python3
"""UCERF3 FM3.1 per-branch rupture rates: download validation, build, verify.

Pure standard library. The compound fault-system-solution ZIP stores one
`<branch>_rates.bin` member per logic-tree branch: a headerless big-endian
(Java DataOutputStream) float64 vector with one annual rate per rupture.

Subcommands:
  validate-download  check archive size, central-directory hash and the pinned
                     selected members (CRC32, sizes, big-endian decode sanity)
  build              decode selected members with `zipfile`, emit '<d' samples
                     plus samples.jsonl
  verify             independently re-inflate each member from its pinned local
                     header offset with raw zlib, re-decode, byte-compare
                     samples, recompute index stats, reject degenerate output
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import struct
import sys
import zipfile
import zlib
from pathlib import Path

DATASET_ID = "opensha_ucerf3_fm31_branch_rupture_rates_f64"
SERIES_ID = "ucerf3_fm31_branch_rupture_rate_f64"
ARCHIVE_BYTES = 849_043_240
CD_OFFSET = 847_882_932
CD_TAIL_SHA256 = "ebfa0e0e7b569355b9f5272730c7b4cf90b686d3092a7de4642faafbabbd9cdd"
ZIP_ENTRY_COUNT = 7323
RUPTURES = 253_706
MEMBER_BYTES = RUPTURES * 8
ALL_FM31_RATES_RE = re.compile(r"^FM3_1_.*_rates\.bin$")
SELECT_RE = re.compile(
    r"^FM3_1_[A-Z]+_(?:EllB|HB08|Shaw09Mod)_DsrTap_CharConst_M5Rate[0-9.]+_MMaxOff7\.6_NoFix_SpatSeisU[23]_rates\.bin$"
)
NAME_RE = re.compile(
    r"^FM3_1_(?P<dm>[A-Z]+)_(?P<scale>[A-Za-z0-9]+)_(?P<slip>Dsr(?:Tap|Uni))_CharConst_"
    r"M5Rate(?P<m5>[0-9.]+)_MMaxOff(?P<mmax>[0-9.]+)_NoFix_SpatSeis(?P<spat>U[23])_rates\.bin$"
)
EXPECTED_SELECTED = 72
EXPECTED_ALL_FM31 = 720
MAX_RATE = 0.1  # per-rupture annual rates sit near 2e-2 at most
MIN_MAX_RATE = 1e-4
MIN_DISTINCT = 10_000
MAX_ZERO_FRACTION = 0.01
# Sibling branches differing in one logic-tree axis must not be near clones
# (DsrTap/DsrUni or same-magnitude-area scaling pairs share ~80% of bit patterns).
MAX_SIBLING_SHARED_FRACTION = 0.05


def load_pins(path: Path) -> list[dict]:
    rows = []
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    if header != ["member_name", "crc32", "compressed_size", "uncompressed_size", "local_header_offset"]:
        raise SystemExit(f"unexpected pin header: {header}")
    for line in lines[1:]:
        if not line.strip():
            continue
        name, crc, csize, usize, off = line.split("\t")
        rows.append(
            {"name": name, "crc32": int(crc, 16), "csize": int(csize), "usize": int(usize), "offset": int(off)}
        )
    names = [r["name"] for r in rows]
    if len(rows) != EXPECTED_SELECTED or names != sorted(names) or len(set(names)) != len(names):
        raise SystemExit(f"pinned member list must hold {EXPECTED_SELECTED} sorted unique names")
    for r in rows:
        if not SELECT_RE.match(r["name"]) or not NAME_RE.match(r["name"]) or r["usize"] != MEMBER_BYTES:
            raise SystemExit(f"pinned member violates selection rule: {r['name']}")
    return rows


def branch_meta(name: str) -> dict:
    m = NAME_RE.match(name)
    if not m:
        raise SystemExit(f"cannot parse branch name: {name}")
    return {
        "fault_model": "FM3_1",
        "deformation_model": m["dm"],
        "scaling_relationship": m["scale"],
        "slip_along_rupture": m["slip"],
        "m5_total_rate": float(m["m5"]),
        "mmax_off_fault": float(m["mmax"]),
        "spatial_seismicity_pdf": m["spat"],
    }


def sample_name(name: str) -> str:
    return name[len("FM3_1_"):-len("_rates.bin")] + ".f64le.bin"


def check_values(values: tuple, label: str) -> dict:
    if len(values) != RUPTURES:
        raise SystemExit(f"{label}: expected {RUPTURES} values, got {len(values)}")
    zeros = 0
    lo = math.inf
    hi = -math.inf
    for v in values:
        if not math.isfinite(v) or v < 0.0:
            raise SystemExit(f"{label}: non-finite or negative rate {v!r}")
        if v == 0.0:
            zeros += 1
        if v < lo:
            lo = v
        if v > hi:
            hi = v
    if not (MIN_MAX_RATE <= hi <= MAX_RATE):
        raise SystemExit(f"{label}: implausible maximum annual rate {hi!r}")
    if zeros > MAX_ZERO_FRACTION * RUPTURES:
        raise SystemExit(f"{label}: too many zero rates ({zeros})")
    distinct = len(set(values))
    if distinct < MIN_DISTINCT:
        raise SystemExit(f"{label}: degenerate, only {distinct} distinct values")
    top_count = collections.Counter(values).most_common(1)[0][1]
    return {
        "min": lo,
        "max": hi,
        "zero_count": zeros,
        "distinct_values": distinct,
        "most_common_value_count": top_count,
        "sum": math.fsum(values),
    }


def central_directory(archive: Path) -> list[dict]:
    with archive.open("rb") as fh:
        fh.seek(CD_OFFSET)
        tail = fh.read()
    if hashlib.sha256(tail).hexdigest() != CD_TAIL_SHA256:
        raise SystemExit("central directory + EOCD bytes do not match the pinned SHA-256")
    eocd = tail.rfind(b"PK\x05\x06")
    sig, _d, _cd, n_disk, n_total, cd_size, cd_off, _c = struct.unpack_from("<4s4H2IH", tail, eocd)
    if n_total != ZIP_ENTRY_COUNT or cd_off != CD_OFFSET or cd_size != eocd:
        raise SystemExit("EOCD fields changed")
    entries = []
    p = 0
    while tail[p:p + 4] == b"PK\x01\x02":
        f = struct.unpack_from("<4s6H3I5H2I", tail, p)
        n, x, c = f[10], f[11], f[12]
        entries.append(
            {"name": tail[p + 46:p + 46 + n].decode("utf-8"), "method": f[4], "crc32": f[7],
             "csize": f[8], "usize": f[9], "offset": f[16]}
        )
        p += 46 + n + x + c
    if len(entries) != ZIP_ENTRY_COUNT:
        raise SystemExit(f"central directory lists {len(entries)} entries")
    return entries


def inflate_at(fh, pin: dict) -> bytes:
    """Independent decode path: parse the local header and raw-inflate."""
    fh.seek(pin["offset"])
    hdr = fh.read(30)
    sig, _ver, flags, method, _t, _d, crc, csize, usize, nlen, xlen = struct.unpack("<4s5H3I2H", hdr)
    if sig != b"PK\x03\x04" or method != 8 or flags & 0x1:
        raise SystemExit(f"bad local header for {pin['name']}")
    name = fh.read(nlen).decode("utf-8")
    fh.read(xlen)
    if name != pin["name"]:
        raise SystemExit(f"local header name mismatch at {pin['offset']}: {name}")
    if not flags & 0x8 and (crc != pin["crc32"] or csize != pin["csize"] or usize != pin["usize"]):
        raise SystemExit(f"local header metadata mismatch for {name}")
    comp = fh.read(pin["csize"])
    d = zlib.decompressobj(-zlib.MAX_WBITS)
    data = d.decompress(comp) + d.flush()
    if not d.eof or len(data) != pin["usize"] or (zlib.crc32(data) & 0xFFFFFFFF) != pin["crc32"]:
        raise SystemExit(f"inflate/CRC mismatch for {name}")
    return data


def sibling_check(raws: dict) -> float:
    """Reject near-clone siblings: for every pair of branches that differ in
    exactly one logic-tree axis, the fraction of rupture positions holding an
    identical float64 bit pattern must stay below MAX_SIBLING_SHARED_FRACTION."""
    keys = {n: tuple(branch_meta(n).values()) for n in raws}
    words = {n: memoryview(raws[n]).cast("Q") for n in raws}
    names = sorted(raws)
    worst = 0.0
    pairs = 0
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if sum(x != y for x, y in zip(keys[a], keys[b])) != 1:
                continue
            shared = sum(map(int.__eq__, words[a], words[b])) / RUPTURES
            pairs += 1
            worst = max(worst, shared)
            if shared >= MAX_SIBLING_SHARED_FRACTION:
                raise SystemExit(f"near-clone siblings {a} / {b}: {shared:.3f} positions identical")
    if pairs == 0:
        raise SystemExit("no single-axis sibling pairs to check")
    return worst


def cmd_validate_download(args) -> None:
    archive = Path(args.archive)
    if archive.stat().st_size != ARCHIVE_BYTES:
        raise SystemExit(f"archive size {archive.stat().st_size} != {ARCHIVE_BYTES}")
    pins = load_pins(Path(args.pins))
    entries = central_directory(archive)
    by_name = {e["name"]: e for e in entries}
    all_fm31 = sorted(n for n in by_name if ALL_FM31_RATES_RE.match(n))
    if len(all_fm31) != EXPECTED_ALL_FM31 or any(by_name[n]["usize"] != MEMBER_BYTES for n in all_fm31):
        raise SystemExit("FM3_1 rates member population changed")
    selected = [n for n in all_fm31 if SELECT_RE.match(n)]
    if selected != [p["name"] for p in pins]:
        raise SystemExit("selected member list differs from pins")
    for p in pins:
        e = by_name[p["name"]]
        if (e["crc32"], e["csize"], e["usize"], e["offset"], e["method"]) != (
            p["crc32"], p["csize"], p["usize"], p["offset"], 8
        ):
            raise SystemExit(f"central directory entry differs from pin: {p['name']}")
    with archive.open("rb") as fh:
        for i, p in enumerate(pins):
            data = inflate_at(fh, p)
            check_values(struct.unpack(f">{RUPTURES}d", data), p["name"])
    digest = hashlib.sha256()
    with archive.open("rb") as fh:
        while block := fh.read(16 * 1024 * 1024):
            digest.update(block)
    actual = digest.hexdigest()
    if args.expected_sha256 and actual != args.expected_sha256:
        raise SystemExit(f"archive SHA-256 mismatch: {actual}")
    print(f"download_validation=ok bytes={ARCHIVE_BYTES} entries={ZIP_ENTRY_COUNT} "
          f"fm31_rates={len(all_fm31)} selected={len(pins)} archive_sha256={actual}")


def cmd_build(args) -> None:
    archive = Path(args.archive)
    data_root = Path(args.data_root)
    pins = load_pins(Path(args.pins))
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows = []
    hashes = set()
    with zipfile.ZipFile(archive) as zf:
        names = sorted(n for n in zf.namelist() if SELECT_RE.match(n))
        if names != [p["name"] for p in pins]:
            raise SystemExit("archive selection differs from pinned members")
        for p in pins:
            info = zf.getinfo(p["name"])
            if info.CRC != p["crc32"] or info.file_size != MEMBER_BYTES:
                raise SystemExit(f"zip metadata mismatch: {p['name']}")
            data = zf.read(p["name"])  # zipfile checks the CRC32
            values = struct.unpack(f">{RUPTURES}d", data)
            st = check_values(values, p["name"])
            raw = struct.pack(f"<{RUPTURES}d", *values)
            sha = hashlib.sha256(raw).hexdigest()
            if sha in hashes:
                raise SystemExit(f"duplicate sample payload: {p['name']}")
            hashes.add(sha)
            out = out_dir / sample_name(p["name"])
            out.write_bytes(raw)
            # min/max from the stored little-endian float64 (identical bit patterns)
            stored = struct.unpack(f"<{RUPTURES}d", raw)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": RUPTURES,
                "min": min(stored),
                "max": max(stored),
                "zero_count": st["zero_count"],
                "distinct_values": st["distinct_values"],
                "sha256": sha,
                "source_member": p["name"],
                "source_crc32": f"{p['crc32']:08x}",
                **branch_meta(p["name"]),
            }
            rows.append(row)
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "total_values": sum(r["value_count"] for r in rows),
        "global_min": min(r["min"] for r in rows),
        "global_max": max(r["max"] for r in rows),
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(stats))


def cmd_verify(args) -> None:
    archive = Path(args.archive)
    data_root = Path(args.data_root)
    pins = load_pins(Path(args.pins))
    manifest_counts = (int(args.expected_count), int(args.expected_bytes))
    rows = [json.loads(l) for l in Path(args.index).read_text(encoding="utf-8").splitlines() if l.strip()]
    if len(rows) != len(pins):
        raise SystemExit(f"index has {len(rows)} rows, expected {len(pins)}")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*.bin"))
    if on_disk != sorted(sample_name(p["name"]) for p in pins):
        raise SystemExit("sample files on disk differ from the pinned selection")
    hashes = set()
    total = 0
    branches = collections.defaultdict(set)
    raws = {}
    with archive.open("rb") as fh:
        for row, p in zip(rows, pins):
            if row["source_member"] != p["name"]:
                raise SystemExit(f"index order/member mismatch: {row['source_member']}")
            expect_fixed = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": MEMBER_BYTES, "value_count": RUPTURES,
            }
            for k, v in expect_fixed.items():
                if row.get(k) != v:
                    raise SystemExit(f"{p['name']}: index field {k}={row.get(k)!r}, expected {v!r}")
            for k, v in branch_meta(p["name"]).items():
                if row.get(k) != v:
                    raise SystemExit(f"{p['name']}: metadata {k} mismatch")
                branches[k].add(v)
            path = data_root / row["sample_path"]
            if path.name != sample_name(p["name"]) or path.parent != out_dir:
                raise SystemExit(f"unexpected sample path {row['sample_path']}")
            raw = path.read_bytes()
            source = inflate_at(fh, p)
            values = struct.unpack(f">{RUPTURES}d", source)
            st = check_values(values, p["name"])
            expected = b"".join(source[i:i + 8][::-1] for i in range(0, len(source), 8))
            if raw != expected:
                raise SystemExit(f"{p['name']}: sample bytes differ from byte-swapped source")
            stored = struct.unpack(f"<{RUPTURES}d", raw)
            if row["min"] != min(stored) or row["max"] != max(stored):
                raise SystemExit(f"{p['name']}: index min/max mismatch")
            if row["zero_count"] != st["zero_count"] or row["distinct_values"] != st["distinct_values"]:
                raise SystemExit(f"{p['name']}: index zero/distinct counts mismatch")
            sha = hashlib.sha256(raw).hexdigest()
            if sha != row["sha256"] or sha in hashes:
                raise SystemExit(f"{p['name']}: sha mismatch or duplicate payload")
            hashes.add(sha)
            total += len(raw)
            raws[p["name"]] = raw
    expected_levels = {
        "deformation_model": 4, "scaling_relationship": 3, "slip_along_rupture": 1,
        "m5_total_rate": 3, "mmax_off_fault": 1, "spatial_seismicity_pdf": 2,
    }
    for k, n in expected_levels.items():
        if len(branches[k]) != n:
            raise SystemExit(f"logic-tree coverage changed for {k}: {sorted(branches[k])}")
    worst = sibling_check(raws)
    if (len(rows), total) != manifest_counts:
        raise SystemExit(f"realized ({len(rows)}, {total}) != manifest {manifest_counts}")
    print(f"verify=ok samples={len(rows)} bytes={total} values={len(rows) * RUPTURES} "
          f"max_sibling_shared_fraction={worst:.4f}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("validate-download", "build", "verify"):
        s = sub.add_parser(name)
        s.add_argument("--archive", required=True)
        s.add_argument("--pins", required=True)
        if name == "validate-download":
            s.add_argument("--expected-sha256", default="")
        else:
            s.add_argument("--data-root", required=True)
            s.add_argument("--samples-dir", required=True)
            s.add_argument("--index", required=True)
        if name == "build":
            s.add_argument("--stats", required=True)
        if name == "verify":
            s.add_argument("--expected-count", required=True)
            s.add_argument("--expected-bytes", required=True)
    args = ap.parse_args()
    {"validate-download": cmd_validate_download, "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
