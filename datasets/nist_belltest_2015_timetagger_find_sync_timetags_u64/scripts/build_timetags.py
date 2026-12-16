#!/usr/bin/env python3
"""Decode the pinned NIST Bell-test find_sync time-tagger files.

Each zip holds one .dat file written by bell_server/ttag_stream.py
(TTagLogging.run): a sequence of transfer blocks. Each block is N records of
three little-endian uint64 words (channel, timetag, transfer number), written
as data.T.tofile(), followed by ONE wall-clock marker record
(64, YYYYMMDDhhmmss of the host GPS clock, transfer number). The channel-64
markers are not time-tagger events; they are removed. Everything else is kept
in stored order:

  timetag_u64 (primary)   the timetag word of every event record, LE uint64
  channel_u8 (auxiliary)  the channel word of every event record, LE uint8
                          (values 0..7, lossless narrowing)

One sample per run file per station. Local files only.
"""
import argparse
import collections
import datetime
import hashlib
import json
import sys
import zipfile
from array import array
from pathlib import Path

DATASET_ID = "nist_belltest_2015_timetagger_find_sync_timetags_u64"
PRIMARY = "timetag_u64"
AUX = "channel_u8"
MARKER = 64
EVENT_CHANNELS = set(range(8))
MIN_EVENTS = 100_000
MAX_BACKSTEPS = 10


def load_sources(path):
    lines = Path(path).read_text().splitlines()
    hdr = lines[0].split("\t")
    return [dict(zip(hdr, ln.split("\t"))) for ln in lines[1:]]


def stamp_ok(v):
    try:
        d = datetime.datetime.strptime(str(v), "%Y%m%d%H%M%S")
    except ValueError:
        return False
    return datetime.datetime(2015, 9, 18) <= d < datetime.datetime(2015, 9, 21)


def decode(data):
    """Return (timetags array('Q'), channels array('B'), info dict)."""
    if not data or len(data) % 24:
        raise ValueError(f"member length {len(data)} not a positive multiple of 24")
    words = array("Q")
    words.frombytes(data)
    if sys.byteorder != "little":
        words.byteswap()
    ch = words[0::3]
    tt = words[1::3]
    xf = words[2::3]
    n = len(ch)
    markers = [i for i, c in enumerate(ch) if c == MARKER]
    if not markers or markers[-1] != n - 1:
        raise ValueError("file does not end with a wall-clock marker record")
    stamps = []
    start = 0
    for blk, m in enumerate(markers):
        if xf[m] != blk:
            raise ValueError(f"marker {m} transfer {xf[m]} != block {blk}")
        if not stamp_ok(tt[m]):
            raise ValueError(f"marker {m} stamp {tt[m]} invalid")
        stamps.append(tt[m])
        seg = xf[start:m]
        if seg and (min(seg) != blk or max(seg) != blk):
            raise ValueError(f"block {blk}: transfer numbers {min(seg)}..{max(seg)}")
        start = m + 1
    mset = set(markers)
    keep = [i for i in range(n) if i not in mset] if len(markers) < n else []
    times = array("Q", (tt[i] for i in keep))
    chans_list = [ch[i] for i in keep]
    bad = set(chans_list) - EVENT_CHANNELS
    if bad:
        raise ValueError(f"unexpected channels {sorted(bad)}")
    chans = array("B", chans_list)
    back = eq = 0
    max_back = 0
    for a, b in zip(times, times[1:]):
        if b < a:
            back += 1
            max_back = max(max_back, a - b)
        elif b == a:
            eq += 1
    counts = collections.Counter(chans_list)
    info = {
        "records": n,
        "marker_records": len(markers),
        "wallclock_stamps": stamps,
        "events": len(times),
        "channel_counts": {str(k): counts[k] for k in sorted(counts)},
        "backsteps": back,
        "max_backstep_ticks": max_back,
        "equal_steps": eq,
    }
    return times, chans, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--download-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    dl = Path(a.download_dir)
    sdir = {s: root / "samples" / DATASET_ID / s for s in (PRIMARY, AUX)}
    for d in sdir.values():
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    idx_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = root / "filtered" / DATASET_ID / "ingest_stats.json"
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    rows = load_sources(a.sources)
    index = []
    hashes = {}
    per_file = []
    for r in rows:
        zpath = dl / r["station"] / r["date"] / (r["member"] + ".zip")
        with zipfile.ZipFile(zpath) as z:
            infos = z.infolist()
            if len(infos) != 1 or infos[0].filename != r["member"]:
                raise SystemExit(f"{zpath}: unexpected members")
            data = z.read(infos[0])
        try:
            times, chans, info = decode(data)
        except ValueError as exc:
            raise SystemExit(f"{zpath}: {exc}")
        cc = info["channel_counts"]
        if info["events"] < MIN_EVENTS or int(cc.get("6", 0)) == 0 or int(cc.get("2", 0)) + int(cc.get("4", 0)) == 0:
            raise SystemExit(f"{zpath}: not a standard find_sync stream ({info['events']} events, channels {cc})")
        if info["backsteps"] > MAX_BACKSTEPS:
            raise SystemExit(f"{zpath}: {info['backsteps']} backward timetag steps > {MAX_BACKSTEPS}")
        if len(set(times)) < 1000:
            raise SystemExit(f"{zpath}: degenerate timetags")
        name = f"{r['station']}_{r['date']}_{r['run']}"
        if sys.byteorder != "little":
            times.byteswap()
        tb = times.tobytes()
        if sys.byteorder != "little":
            times.byteswap()
        cb = chans.tobytes()
        h = hashlib.sha256(tb).hexdigest()
        if h in hashes:
            raise SystemExit(f"{name}: duplicate primary sample of {hashes[h]}")
        hashes[h] = name
        meta = {
            "station": r["station"], "tagger": {"alice": "T1", "bob": "T2"}[r["station"]],
            "run": f"{r['date']}/{r['run']}", "source_key": r["key"], "source_member": r["member"],
        }
        for sid, blob, kind, width, vmin, vmax in (
            (PRIMARY, tb, "uint", 64, min(times), max(times)),
            (AUX, cb, "uint", 8, min(chans), max(chans)),
        ):
            p = sdir[sid] / f"{name}.bin"
            p.write_bytes(blob)
            row = {
                "dataset_id": DATASET_ID, "series_id": sid,
                "sample_path": str(p.relative_to(root)),
                "numeric_kind": kind, "bit_width": width, "endianness": "little",
                "element_size_bytes": width // 8, "sample_size_bytes": len(blob),
                "value_count": len(blob) // (width // 8),
                "min": vmin, "max": vmax, "sha256": hashlib.sha256(blob).hexdigest(),
                **meta,
            }
            if sid == PRIMARY:
                row.update({
                    "first": times[0], "last": times[-1],
                    "span_ticks": times[-1] - times[0],
                    "distinct_values": len(set(times)),
                    "records": info["records"], "marker_records": info["marker_records"],
                    "wallclock_stamps": info["wallclock_stamps"],
                    "channel_counts": cc, "backsteps": info["backsteps"],
                    "max_backstep_ticks": info["max_backstep_ticks"],
                    "equal_steps": info["equal_steps"],
                })
            index.append(row)
        per_file.append({"sample": name, **meta, **{k: v for k, v in info.items()}})
        print(f"{name}: events={info['events']} markers={info['marker_records']} "
              f"first={times[0]} last={times[-1]} back={info['backsteps']} eq={info['equal_steps']} ch={cc}")

    with open(idx_path, "w") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    prim = [x for x in index if x["series_id"] == PRIMARY]
    vals = sorted(x["value_count"] for x in prim)
    n = len(vals)
    median = vals[n // 2] if n % 2 else (vals[n // 2 - 1] + vals[n // 2]) / 2
    summary = {
        "samples": n,
        "primary_values": sum(vals),
        "primary_bytes": sum(x["sample_size_bytes"] for x in prim),
        "aux_bytes": sum(x["sample_size_bytes"] for x in index if x["series_id"] == AUX),
        "median_values": median, "min_values": vals[0], "max_values": vals[-1],
        "marker_records_removed": sum(x["marker_records"] for x in prim),
        "backsteps_total": sum(x["backsteps"] for x in prim),
        "equal_steps_total": sum(x["equal_steps"] for x in prim),
        "global_min": min(x["min"] for x in prim), "global_max": max(x["max"] for x in prim),
        "files": per_file,
    }
    stats_path.write_text(json.dumps(summary, indent=1) + "\n")
    print(json.dumps({k: v for k, v in summary.items() if k != "files"}))


if __name__ == "__main__":
    main()
