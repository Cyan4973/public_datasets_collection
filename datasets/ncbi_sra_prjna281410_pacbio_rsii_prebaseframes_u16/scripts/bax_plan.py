#!/usr/bin/env python3
"""Plan, fetch-list and validate the byte ranges needed from one RS II bax.h5.

Subcommands
  need    walk the cached HDF5 metadata; if bytes are missing, write a curl
          config listing coalesced byte ranges and exit 10; otherwise decode
          every selected chunk, write plan.json and exit 0.
  commit  move complete ``<off>_<len>.bin.part`` files into place, delete
          truncated ones.

Selection rule (fixed): ZMWs in hole order with HoleStatus == 0 (SEQUENCING),
ZMWMetrics/Productivity == 1 (productive, single polymerase) and
NumEvent >= 1000; the first N_SELECT of them. Per-ZMW offsets into the base
call arrays are the cumulative NumEvent over ALL holes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5range as H  # noqa: E402

BC = "/PulseData/BaseCalls/"
P_PBF = BC + "PreBaseFrames"
P_NUM = BC + "ZMW/NumEvent"
P_STATUS = BC + "ZMW/HoleStatus"
P_HOLE = BC + "ZMW/HoleNumber"
P_PROD = BC + "ZMWMetrics/Productivity"
N_SELECT = 1500
MIN_EVENTS = 1000
MAX_MERGE = 8 << 20
EXIT_NEED = 10


def check_dataset(ds, elem_size, signed, rank=1):
    if len(ds.dims) != rank or ds.elem_size != elem_size or ds.signed != signed or ds.big_endian:
        raise H.H5Error(f"unexpected type/shape for {ds.name}: {ds.describe()}")


def zmw_tables(f):
    """Return descriptors and integer arrays of the ZMW tables, aggregating
    missing ranges across datasets."""
    descs = {}
    missing = []
    for key, path, es, sg in (
        ("num", P_NUM, 4, True),
        ("status", P_STATUS, 1, False),
        ("hole", P_HOLE, 4, False),
        ("prod", P_PROD, 1, False),
        ("pbf", P_PBF, 2, False),
    ):
        try:
            ds = f.dataset(path)
        except H.Need as need:
            missing.extend(need.ranges)
            continue
        check_dataset(ds, es, sg)
        descs[key] = ds
    if missing:
        raise H.Need(missing)
    arrays = {}
    for key in ("num", "status", "hole", "prod"):
        try:
            arrays[key] = H.as_ints(descs[key], f.read_all(descs[key]))
        except H.Need as need:
            missing.extend(need.ranges)
    if missing:
        raise H.Need(missing)
    return descs, arrays


def select(arrays, pbf_len):
    num, status, hole, prod = arrays["num"], arrays["status"], arrays["hole"], arrays["prod"]
    n = len(num)
    if not (len(status) == len(hole) == len(prod) == n):
        raise H.H5Error("ZMW table length mismatch")
    if hole != sorted(hole) or len(set(hole)) != n:
        raise H.H5Error("HoleNumber not strictly increasing")
    if min(num) < 0:
        raise H.H5Error("negative NumEvent")
    if sum(num) != pbf_len:
        raise H.H5Error(f"sum(NumEvent)={sum(num)} != PreBaseFrames length {pbf_len}")
    picks = []
    offset = 0
    for i in range(n):
        if status[i] == 0 and prod[i] == 1 and num[i] >= MIN_EVENTS and len(picks) < N_SELECT:
            picks.append({"index": i, "hole_number": hole[i], "offset": offset, "num_event": num[i]})
        offset += num[i]
    if len(picks) != N_SELECT:
        raise H.H5Error(f"only {len(picks)} qualifying ZMWs")
    return picks


def needed_chunks(f, pbf, picks):
    end = picks[-1]["offset"] + picks[-1]["num_event"]
    chunks = f.chunk_list(pbf, 0, end)
    cl = pbf.chunk_dims[0]
    want = set()
    for p in picks:
        a = p["offset"] // cl
        b = (p["offset"] + p["num_event"] - 1) // cl
        want.update(range(a, b + 1))
    have = {c[0] // cl: c for c in chunks}
    if not want <= set(have):
        raise H.H5Error("chunk index does not cover selected ZMWs")
    return [have[k] for k in sorted(want)]


def chunk_list_sha256(chunks):
    text = "".join(f"{o}\t{a}\t{s}\t{m}\n" for o, a, s, m in chunks)
    return hashlib.sha256(text.encode()).hexdigest()


def plan(store_dir: Path, size: int, decode: bool, need_chunks: bool = True):
    store = H.RangeStore(store_dir, size)
    f = H.H5File(store)
    if f.eof != size:
        raise H.H5Error(f"superblock EOF {f.eof} != pinned size {size}")
    descs, arrays = zmw_tables(f)
    pbf = descs["pbf"]
    if pbf.layout_class != 2 or pbf.chunk_dims != [16384, 2] or [x[0] for x in pbf.filters] != [1]:
        raise H.H5Error(f"unexpected PreBaseFrames layout {pbf.describe()}")
    picks = select(arrays, pbf.dims[0])
    chunks = needed_chunks(f, pbf, picks)
    missing = f.chunk_ranges_missing(chunks) if need_chunks else []
    if missing:
        raise H.Need(missing)
    if decode and need_chunks:
        for _o, addr, sz, fm in chunks:
            f.decode_chunk(pbf, addr, sz, fm)
    return {
        "file_size": size,
        "datasets": {k: v.describe() for k, v in descs.items()},
        "n_holes": len(arrays["num"]),
        "pbf_length": pbf.dims[0],
        "selected": picks,
        "selected_values": sum(p["num_event"] for p in picks),
        "chunk_count": len(chunks),
        "chunk_bytes": sum(c[2] for c in chunks),
        "chunk_list_sha256": chunk_list_sha256(chunks),
    }


def coalesce(ranges, store):
    out = []
    for off, ln in sorted(set(ranges)):
        if store.has(off, ln):
            continue
        if out and off <= out[-1][0] + out[-1][1] and off + ln - out[-1][0] <= MAX_MERGE:
            s = out[-1][0]
            out[-1] = (s, max(out[-1][1], off + ln - s))
        else:
            out.append((off, ln))
    return out


def write_config(path: Path, url: str, store_dir: Path, ranges):
    lines = []
    for i, (off, ln) in enumerate(ranges):
        if i:
            lines.append("next")
        out = store_dir / f"{off}_{ln}.bin.part"
        lines += [
            f'url = "{url}"',
            f'range = "{off}-{off + ln - 1}"',
            f'output = "{out}"',
            "fail",
            "silent",
            "show-error",
            "location",
            "retry = 10",
            "retry-delay = 5",
            "retry-all-errors",
            "connect-timeout = 60",
            "speed-limit = 1024",
            "speed-time = 120",
        ]
    path.write_text("\n".join(lines) + "\n")


def cmd_need(a):
    store_dir = Path(a.store)
    store_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = plan(store_dir, a.size, decode=True, need_chunks=not a.metadata_only)
    except H.Need as need:
        ranges = coalesce(need.ranges, H.RangeStore(store_dir, a.size))
        write_config(Path(a.config), a.url, store_dir, ranges)
        print(f"need ranges={len(ranges)} bytes={sum(r[1] for r in ranges)}")
        return EXIT_NEED
    for key in ("chunk_list_sha256", "selected_values", "chunk_count"):
        pin = getattr(a, key)
        if pin is not None and str(result[key]) != str(pin):
            raise SystemExit(f"pin mismatch {key}: got {result[key]} want {pin}")
    Path(a.plan).write_text(json.dumps(result, indent=1) + "\n")
    print(
        f"complete holes={result['n_holes']} selected={len(result['selected'])} "
        f"values={result['selected_values']} chunks={result['chunk_count']} "
        f"chunk_bytes={result['chunk_bytes']} chunk_list_sha256={result['chunk_list_sha256']}"
    )
    return 0


def cmd_commit(a):
    store_dir = Path(a.store)
    ok = bad = 0
    for name in sorted(os.listdir(store_dir)):
        if not name.endswith(".bin.part"):
            continue
        p = store_dir / name
        m = H.RANGE_RE.match(name[:-5])
        if m and p.stat().st_size == int(m.group(2)):
            p.rename(store_dir / name[:-5])
            ok += 1
        else:
            p.unlink()
            bad += 1
    print(f"commit ok={ok} discarded={bad}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    n = sub.add_parser("need")
    n.add_argument("--store", required=True)
    n.add_argument("--size", type=int, required=True)
    n.add_argument("--url", required=True)
    n.add_argument("--config", required=True)
    n.add_argument("--plan", required=True)
    n.add_argument("--chunk_list_sha256")
    n.add_argument("--selected_values")
    n.add_argument("--chunk_count")
    n.add_argument("--metadata-only", action="store_true", help="probe mode: stop once the chunk list is known")
    c = sub.add_parser("commit")
    c.add_argument("--store", required=True)
    a = ap.parse_args()
    return cmd_need(a) if a.cmd == "need" else cmd_commit(a)


if __name__ == "__main__":
    sys.exit(main())
