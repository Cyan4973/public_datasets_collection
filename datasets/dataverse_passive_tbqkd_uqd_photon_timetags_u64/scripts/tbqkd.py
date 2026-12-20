#!/usr/bin/env python3
"""Download validation and build for the passive time-bin QKD time-tag recipe.

Source format (dataset README, Dataverse datafile 6933509): binary little-endian
records of 9 bytes each, byte 0 = channel number (uint8), bytes 1-8 = time tag
(uint64, units of 156.25 ps). Channel 11 is a ~1 pps GPS sync channel.

Subcommands:
  selftest                      parser/writer self-test on synthetic records
  check-meta                    dataset JSON (license, version, pinned files)
  check-file                    one downloaded file or bounded prefix
  build                         emit samples, index and ingest stats

Pure standard library; run with python3 -I.
"""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import os
import struct
import sys
import tempfile
from array import array
from pathlib import Path

DATASET_ID = "dataverse_passive_tbqkd_uqd_photon_timetags_u64"
RECORD = struct.Struct("<BQ")
RECORD_BYTES = 9
WINDOW_BYTES = 65529  # 7281 records, pinned head/prefix-tail windows
GPS_CHANNEL = 11
ALLOWED_CHANNELS = {
    "bob": {11, 12, 13},
    "alice": {1, 2, 3, 4, 5, 6, 7, 8, 9, 11},
}
REQUIRED_DETECTOR_CHANNELS = {"bob": 2, "alice": 4}
MAX_BACKSTEPS = 10_000
MIN_RECORDS = 100_000
MIN_INCREASING_STEPS = 1_000
SERIES_TAG = {"bob": "bob_timetag_u64", "alice": "alice_timetag_u64"}
SERIES_CHANNEL = "channel_u8"
EXPECTED_LICENSE = "CC0-1.0"


def fail(message: str) -> None:
    raise SystemExit(f"ERROR: {message}")


def load_sources(path: Path) -> list[dict]:
    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    if len(rows) != 14:
        fail(f"{path}: expected 14 pinned sources, got {len(rows)}")
    for row in rows:
        for key in ("file_bytes", "fetch_bytes", "datafile_id"):
            row[key] = int(row[key])
        if row["station"] not in ALLOWED_CHANNELS:
            fail(f"unknown station {row['station']!r}")
        if row["fetch_bytes"] % RECORD_BYTES or row["file_bytes"] % RECORD_BYTES:
            fail(f"{row['sample_id']}: pinned sizes are not multiples of 9")
        row["is_prefix"] = row["fetch_bytes"] < row["file_bytes"]
        if row["station"] == "bob" and row["is_prefix"]:
            fail(f"{row['sample_id']}: Bob files are taken whole")
        if row["is_prefix"] and (len(row["head_sha256"]) != 64 or len(row["ptail_sha256"]) != 64):
            fail(f"{row['sample_id']}: prefix needs pinned window hashes")
    return rows


def local_name(row: dict) -> str:
    if row["is_prefix"]:
        return f"{row['station']}/{row['datafile_id']}_prefix_0-{row['fetch_bytes'] - 1}.dat"
    return f"{row['station']}/{row['datafile_id']}_{row['filename']}"


def file_digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def check_identity(row: dict, path: Path) -> dict:
    size = path.stat().st_size
    if size != row["fetch_bytes"]:
        fail(f"{row['sample_id']}: size {size} != pinned {row['fetch_bytes']}")
    if not row["is_prefix"]:
        md5 = file_digest(path, "md5")
        if md5 != row["md5"]:
            fail(f"{row['sample_id']}: md5 {md5} != pinned {row['md5']}")
        return {"md5": md5}
    with path.open("rb") as fh:
        head = fh.read(WINDOW_BYTES)
        fh.seek(size - WINDOW_BYTES)
        tail = fh.read(WINDOW_BYTES)
    if hashlib.sha256(head).hexdigest() != row["head_sha256"]:
        fail(f"{row['sample_id']}: head window sha256 mismatch")
    if hashlib.sha256(tail).hexdigest() != row["ptail_sha256"]:
        fail(f"{row['sample_id']}: prefix-tail window sha256 mismatch")
    return {"head_sha256": row["head_sha256"], "ptail_sha256": row["ptail_sha256"]}


def decode(buf: bytes, station: str, label: str, tags: array | None = None, chans: array | None = None) -> dict:
    """Decode 9-byte records, optionally collecting tags/channels, and check semantics."""
    if len(buf) % RECORD_BYTES:
        fail(f"{label}: length {len(buf)} is not a multiple of 9")
    n = len(buf) // RECORD_BYTES
    allowed = ALLOWED_CHANNELS[station]
    counts = collections.Counter()
    prev = None
    backsteps = equal = increasing = 0
    max_back = 0
    tmin = None
    tmax = 0
    first = None
    gps = []
    epoch10 = epoch13 = 0
    for ch, t in RECORD.iter_unpack(buf):
        counts[ch] += 1
        if ch != GPS_CHANNEL:
            ep = t >> 32
            if ep == 10:
                epoch10 += 1
            elif ep == 13:
                epoch13 += 1
        if prev is None:
            first = t
            tmin = t
        else:
            if t > prev:
                increasing += 1
            elif t == prev:
                equal += 1
            else:
                backsteps += 1
                if prev - t > max_back:
                    max_back = prev - t
            if t < tmin:
                tmin = t
        if t > tmax:
            tmax = t
        if ch == GPS_CHANNEL:
            gps.append(t)
        prev = t
        if tags is not None:
            tags.append(t)
            chans.append(ch)
    if n < MIN_RECORDS:
        fail(f"{label}: only {n} records")
    bad = sorted(set(counts) - allowed)
    if bad:
        fail(f"{label}: channels {bad} outside the {station} channel set {sorted(allowed)}")
    detectors = [c for c in counts if c != GPS_CHANNEL]
    if len(detectors) < REQUIRED_DETECTOR_CHANNELS[station]:
        fail(f"{label}: only detector channels {sorted(detectors)}")
    if GPS_CHANNEL not in counts:
        fail(f"{label}: no GPS channel 11 tag")
    if first != 0:
        fail(f"{label}: first tag {first} != 0 (tags restart at 0 per acquisition file)")
    if backsteps > MAX_BACKSTEPS:
        fail(f"{label}: {backsteps} backward steps > {MAX_BACKSTEPS}")
    if increasing < MIN_INCREASING_STEPS:
        fail(f"{label}: only {increasing} increasing steps")
    gps_d = [gps[i + 1] - gps[i] for i in range(len(gps) - 1)]
    return {
        "record_count": n,
        "first_tag": first,
        "last_tag": prev,
        "min_tag": tmin,
        "max_tag": tmax,
        "max_tag_bits": tmax.bit_length(),
        "increasing_steps": increasing,
        "equal_steps": equal,
        "backsteps": backsteps,
        "max_backstep_ticks": max_back,
        "channel_counts": {str(k): counts[k] for k in sorted(counts)},
        "gps_tags": len(gps),
        "detector_tags_epoch10": epoch10,
        "detector_tags_epoch13": epoch13,
        "gps_median_interval_ticks": sorted(gps_d)[len(gps_d) // 2] if gps_d else None,
    }


def u64_bytes(values: array) -> bytes:
    if values.itemsize != 8:
        fail("array('Q') is not 8 bytes on this platform")
    if sys.byteorder != "little":
        values = array("Q", values)
        values.byteswap()
    return values.tobytes()


def write_atomic(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp_")
    with os.fdopen(fd, "wb") as fh:
        fh.write(data)
    os.replace(tmp, path)


def cmd_selftest(_args) -> None:
    recs = [(11, 0), (12, 5), (13, 5), (12, 1 << 36), (13, (1 << 36) + 7), (11, 6_400_000_000 * 11)]
    # pad to MIN_RECORDS with a strictly increasing alternating detector pattern
    t = recs[-1][1]
    while len(recs) < MIN_RECORDS + 3:
        t += 1234567
        recs.append((12 + (len(recs) & 1), t))
    recs.append((12, t - 99))  # one backward step
    buf = b"".join(RECORD.pack(c, v) for c, v in recs)
    tags, chans = array("Q"), array("B")
    st = decode(buf, "bob", "selftest", tags, chans)
    assert st["record_count"] == len(recs)
    assert st["equal_steps"] == 1 and st["backsteps"] == 1 and st["max_backstep_ticks"] == 99
    assert st["gps_tags"] == 2 and st["channel_counts"]["11"] == 2
    # epoch counts: GPS tag at 11*6.4e9 (epoch 16) excluded; synthetic detector tags
    exp10 = sum(1 for c, v in recs if c != 11 and v >> 32 == 10)
    exp13 = sum(1 for c, v in recs if c != 11 and v >> 32 == 13)
    assert st["detector_tags_epoch10"] == exp10 and st["detector_tags_epoch13"] == exp13
    st_ep = decode(b"".join(RECORD.pack(c, v) for c, v in
                            [(11, 0), (12, 10 << 32), (11, (10 << 32) + 1), (13, (13 << 32) + 5), (12, (14 << 32))]
                            + [(12 + (i & 1), (15 << 32) + i) for i in range(MIN_RECORDS)]), "bob", "selftest-epoch")
    assert st_ep["detector_tags_epoch10"] == 1 and st_ep["detector_tags_epoch13"] == 1, st_ep
    assert list(tags) == [v for _, v in recs] and list(chans) == [c for c, _ in recs]
    raw = u64_bytes(tags)
    assert raw[8 * 3:8 * 4] == (1 << 36).to_bytes(8, "little")
    # independent lane check: byte k of each record -> byte k-1 of each word
    lanes = bytearray(8 * len(recs))
    for k in range(8):
        lanes[k::8] = buf[k + 1::9]
    assert bytes(lanes) == raw and bytes(buf[0::9]) == chans.tobytes()
    for bad, why in ((buf[:-1], "length"), (RECORD.pack(14, 0) + buf[9:], "channel"), (buf[9:], "first")):
        try:
            decode(bad, "bob", "neg")
        except SystemExit:
            continue
        fail(f"selftest: {why} corruption not rejected")
    print("selftest ok")


def cmd_check_meta(args) -> None:
    rows = load_sources(Path(args.sources))
    doc = json.loads(Path(args.dataset_json).read_text(encoding="utf-8"))
    data = doc.get("data", {})
    if (data.get("versionNumber"), data.get("versionMinorNumber"), data.get("versionState")) != (2, 0, "RELEASED"):
        fail(f"dataset version is not 2.0 RELEASED: {data.get('versionNumber')}.{data.get('versionMinorNumber')} {data.get('versionState')}")
    lic = data.get("license") or {}
    if lic.get("rightsIdentifier") != EXPECTED_LICENSE or "publicdomain/zero/1.0" not in str(lic.get("uri")):
        fail(f"dataset license changed: {lic}")
    files = {}
    for entry in data.get("files", []):
        df = entry.get("dataFile", {})
        files[int(df.get("id", -1))] = (entry.get("directoryLabel", "-") or "-", df.get("filename"), df.get("filesize"), df.get("md5"), entry.get("restricted"))
    for row in rows:
        got = files.get(row["datafile_id"])
        want = (row["directory"], row["filename"], row["file_bytes"], row["md5"], False)
        if got != want:
            fail(f"datafile {row['datafile_id']}: metadata {got} != pinned {want}")
    print(f"check-meta ok: CC0-1.0, version 2.0, {len(rows)} pinned datafiles match")


def cmd_check_file(args) -> None:
    rows = {r["sample_id"]: r for r in load_sources(Path(args.sources))}
    row = rows.get(args.sample_id) or fail(f"unknown sample {args.sample_id}")
    path = Path(args.path)
    check_identity(row, path)
    st = decode(path.read_bytes(), row["station"], row["sample_id"])
    print(f"check-file ok {row['sample_id']}: {st['record_count']} records, max_tag_bits {st['max_tag_bits']}, backsteps {st['backsteps']}")


def cmd_build(args) -> None:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root).resolve()
    samples_dir = Path(args.samples_dir)
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "samples": []}
    seen = {}
    for row in rows:
        src = downloads / local_name(row)
        if not src.is_file():
            fail(f"missing download {src}")
        ident = check_identity(row, src)
        buf = src.read_bytes()
        tags, chans = array("Q"), array("B")
        st = decode(buf, row["station"], row["sample_id"], tags, chans)
        raw = u64_bytes(tags)
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            fail(f"{row['sample_id']} duplicates {seen[digest]}")
        seen[digest] = row["sample_id"]
        series = SERIES_TAG[row["station"]]
        tag_path = samples_dir / series / f"{row['sample_id']}.bin"
        ch_path = samples_dir / SERIES_CHANNEL / f"{row['sample_id']}.bin"
        write_atomic(tag_path, raw)
        write_atomic(ch_path, chans.tobytes())
        common = {
            "station": row["station"],
            "scenario": row["scenario"],
            "source_sample_id": row["sample_id"],
            "datafile_id": row["datafile_id"],
            "source_filename": row["filename"],
            "source_file_bytes": row["file_bytes"],
            "source_file_md5": row["md5"],
            "fetched_bytes": row["fetch_bytes"],
            "is_bounded_prefix": row["is_prefix"],
            "byte_range": f"0-{row['fetch_bytes'] - 1}",
            "record_count": st["record_count"],
        }
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": series,
            "sample_path": str(tag_path.resolve().relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 64, "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": len(raw), "value_count": len(tags),
            "role": "primary", **common,
            "min": st["min_tag"], "max": st["max_tag"], "first": st["first_tag"], "last": st["last_tag"],
            "max_tag_bits": st["max_tag_bits"], "increasing_steps": st["increasing_steps"],
            "equal_steps": st["equal_steps"], "backsteps": st["backsteps"],
            "max_backstep_ticks": st["max_backstep_ticks"], "gps_tags": st["gps_tags"],
            "detector_tags_epoch10": st["detector_tags_epoch10"],
            "detector_tags_epoch13": st["detector_tags_epoch13"],
            "sha256": digest,
        })
        ch_raw = chans.tobytes()
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_CHANNEL,
            "sample_path": str(ch_path.resolve().relative_to(data_root)),
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(ch_raw), "value_count": len(chans),
            "role": "auxiliary", **common,
            "min": min(chans), "max": max(chans), "channel_counts": st["channel_counts"],
            "sha256": hashlib.sha256(ch_raw).hexdigest(),
        })
        stats["samples"].append({"sample_id": row["sample_id"], **ident, "fetched_sha256": file_digest(src, "sha256"), **st})
        print(f"{row['sample_id']}: {st['record_count']} tags, max {st['max_tag']} ({st['max_tag_bits']} bits), "
              f"backsteps {st['backsteps']} (max {st['max_backstep_ticks']}), equal {st['equal_steps']}, "
              f"channels {st['channel_counts']}, gps median {st['gps_median_interval_ticks']}, "
              f"detector tags epoch10/13 {st['detector_tags_epoch10']}/{st['detector_tags_epoch13']}")
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(index_path, "".join(json.dumps(r, sort_keys=True) + "\n" for r in index_rows).encode())
    totals = collections.defaultdict(lambda: [0, 0])
    for r in index_rows:
        totals[r["series_id"]][0] += 1
        totals[r["series_id"]][1] += r["sample_size_bytes"]
    stats["series_totals"] = {k: {"sample_count": v[0], "total_size_bytes": v[1]} for k, v in sorted(totals.items())}
    write_atomic(Path(args.stats), (json.dumps(stats, indent=1, sort_keys=True) + "\n").encode())
    print(json.dumps(stats["series_totals"], sort_keys=True))


def main() -> None:
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    m = sub.add_parser("check-meta")
    m.add_argument("--sources", required=True)
    m.add_argument("--dataset-json", required=True)
    c = sub.add_parser("check-file")
    c.add_argument("--sources", required=True)
    c.add_argument("--sample-id", required=True)
    c.add_argument("--path", required=True)
    b = sub.add_parser("build")
    for name in ("--sources", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(name, required=True)
    sub.add_parser("local-name").add_argument("--sources", required=True)
    args = p.parse_args()
    if args.cmd == "local-name":
        for row in load_sources(Path(args.sources)):
            print(f"{row['sample_id']}\t{local_name(row)}")
        return
    {"selftest": cmd_selftest, "check-meta": cmd_check_meta, "check-file": cmd_check_file, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    main()
