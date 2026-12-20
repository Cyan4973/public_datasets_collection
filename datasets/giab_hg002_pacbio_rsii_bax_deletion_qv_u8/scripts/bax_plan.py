#!/usr/bin/env python3
"""Plan, fetch-list and validate the byte ranges needed from one RS II bax.h5.

Subcommands
  need    walk the cached HDF5 metadata; if bytes are missing, write a curl
          config listing coalesced byte ranges and exit 10; otherwise decode
          every selected chunk of every emitted QV dataset, write plan.json
          and exit 0.
  commit  move complete ``<off>_<len>.bin.part`` files into place, delete
          truncated ones.

Run checks (from the file itself): /ScanData/RunInfo BindingKit == 100356300
(DNA/Polymerase Binding Kit P6) and SequencingKit == 100356200 (C4 sequencing
kit), MovieName == the pinned movie, /PulseData/BaseCalls ChangeListID ==
2.3.0.0.140640 (one basecaller build), standard Phred QVDecoding, and
UnitsOrEncoding == 'Phred QV' / IndexField == 'NumEvent' on each QV dataset.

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
# series id -> source dataset (each emitted as its own homogeneous series)
QV_FIELDS = {
    "deletion_qv_u8": BC + "DeletionQV",
    "merge_qv_u8": BC + "MergeQV",
}
P_NUM = BC + "ZMW/NumEvent"
P_STATUS = BC + "ZMW/HoleStatus"
P_HOLE = BC + "ZMW/HoleNumber"
P_PROD = BC + "ZMWMetrics/Productivity"
P_RUNINFO = "/ScanData/RunInfo"
N_SELECT = 500
MIN_EVENTS = 1000
CHUNK_ELEMS = 16384
MAX_MERGE = 8 << 20
EXIT_NEED = 10
EXPECT_RUN = {"BindingKit": "100356300", "SequencingKit": "100356200"}
EXPECT_BASECALLER = "2.3.0.0.140640"
QV_DECODING_PREFIX = "Standard Phred encoding: QV = -10 * log10(p)"


def check_dataset(ds, elem_size, signed, rank=1):
    if len(ds.dims) != rank or ds.elem_size != elem_size or ds.signed != signed or ds.big_endian:
        raise H.H5Error(f"unexpected type/shape for {ds.name}: {ds.describe()}")


def gather(calls):
    """Run each zero-arg callable; aggregate Need ranges across all of them."""
    missing, out = [], []
    for fn in calls:
        try:
            out.append(fn())
        except H.Need as need:
            missing.extend(need.ranges)
            out.append(None)
    if missing:
        raise H.Need(missing)
    return out


def check_run(f, movie):
    run, bc = gather([lambda: f.attributes(P_RUNINFO), lambda: f.attributes(BC.rstrip("/"))])
    for k, v in EXPECT_RUN.items():
        if run.get(k) != v:
            raise H.H5Error(f"RunInfo {k}={run.get(k)!r}, want {v!r} (P6-C4 only)")
    if movie is not None and run.get("MovieName") != movie:
        raise H.H5Error(f"MovieName {run.get('MovieName')!r} != pinned {movie!r}")
    if bc.get("ChangeListID") != EXPECT_BASECALLER:
        raise H.H5Error(f"basecaller ChangeListID {bc.get('ChangeListID')!r} != {EXPECT_BASECALLER}")
    if not str(bc.get("QVDecoding", "")).startswith(QV_DECODING_PREFIX):
        raise H.H5Error(f"unexpected QVDecoding {bc.get('QVDecoding')!r}")
    qa = gather([lambda p=p: f.attributes(p) for p in QV_FIELDS.values()])
    for p, a in zip(QV_FIELDS.values(), qa):
        if a.get("UnitsOrEncoding") != "Phred QV" or a.get("IndexField") != "NumEvent":
            raise H.H5Error(f"{p}: unexpected attributes {a}")
    return {"movie": run.get("MovieName"), "run_code": run.get("RunCode"), "binding_kit": run["BindingKit"],
            "sequencing_kit": run["SequencingKit"], "basecaller": bc["ChangeListID"]}


def zmw_tables(f):
    specs = [("num", P_NUM, 4, True), ("status", P_STATUS, 1, False), ("hole", P_HOLE, 4, False),
             ("prod", P_PROD, 1, False)] + [(sid, p, 1, False) for sid, p in QV_FIELDS.items()]
    dss = gather([lambda p=p: f.dataset(p) for _k, p, _e, _s in specs])
    descs = {}
    for (key, _p, es, sg), ds in zip(specs, dss):
        check_dataset(ds, es, sg)
        descs[key] = ds
    keys = ("num", "status", "hole", "prod")
    raws = gather([lambda k=k: f.read_all(descs[k]) for k in keys])
    arrays = {k: H.as_ints(descs[k], r) for k, r in zip(keys, raws)}
    return descs, arrays


def select(arrays, qv_len):
    num, status, hole, prod = arrays["num"], arrays["status"], arrays["hole"], arrays["prod"]
    n = len(num)
    if not (len(status) == len(hole) == len(prod) == n):
        raise H.H5Error("ZMW table length mismatch")
    if hole != sorted(hole) or len(set(hole)) != n:
        raise H.H5Error("HoleNumber not strictly increasing")
    if min(num) < 0:
        raise H.H5Error("negative NumEvent")
    if sum(num) != qv_len:
        raise H.H5Error(f"sum(NumEvent)={sum(num)} != QV dataset length {qv_len}")
    picks = []
    offset = 0
    for i in range(n):
        if status[i] == 0 and prod[i] == 1 and num[i] >= MIN_EVENTS and len(picks) < N_SELECT:
            picks.append({"index": i, "hole_number": hole[i], "offset": offset, "num_event": num[i]})
        offset += num[i]
    if len(picks) != N_SELECT:
        raise H.H5Error(f"only {len(picks)} qualifying ZMWs")
    return picks


def needed_chunks(f, ds, picks):
    end = picks[-1]["offset"] + picks[-1]["num_event"]
    chunks = f.chunk_list(ds, 0, end)
    cl = ds.chunk_dims[0]
    want = set()
    for p in picks:
        a = p["offset"] // cl
        b = (p["offset"] + p["num_event"] - 1) // cl
        want.update(range(a, b + 1))
    have = {c[0] // cl: c for c in chunks}
    if not want <= set(have):
        raise H.H5Error(f"{ds.name}: chunk index does not cover selected ZMWs")
    return [have[k] for k in sorted(want)]


def chunk_list_sha256(chunks):
    text = "".join(f"{o}\t{a}\t{s}\t{m}\n" for o, a, s, m in chunks)
    return hashlib.sha256(text.encode()).hexdigest()


def plan(store_dir: Path, size: int, decode: bool, need_chunks: bool = True, movie: str | None = None):
    store = H.RangeStore(store_dir, size)
    f = H.H5File(store)
    if f.eof != size:
        raise H.H5Error(f"superblock EOF {f.eof} != pinned size {size}")
    run_info, (descs, arrays) = gather([lambda: check_run(f, movie), lambda: zmw_tables(f)])
    qv_len = None
    for sid in QV_FIELDS:
        ds = descs[sid]
        if ds.layout_class != 2 or ds.chunk_dims != [CHUNK_ELEMS, 1] or [x[0] for x in ds.filters] != [1]:
            raise H.H5Error(f"unexpected {ds.name} layout {ds.describe()}")
        if qv_len is not None and ds.dims[0] != qv_len:
            raise H.H5Error("QV datasets differ in length")
        qv_len = ds.dims[0]
    picks = select(arrays, qv_len)
    chunk_lists = dict(zip(QV_FIELDS, gather([lambda s=s: needed_chunks(f, descs[s], picks) for s in QV_FIELDS])))
    if need_chunks:
        missing = [r for c in chunk_lists.values() for r in f.chunk_ranges_missing(c)]
        if missing:
            raise H.Need(missing)
        if decode:
            for sid, chunks in chunk_lists.items():
                for _o, addr, sz, fm in chunks:
                    f.decode_chunk(descs[sid], addr, sz, fm)
    return {
        "file_size": size,
        "run_info": run_info,
        "datasets": {k: v.describe() for k, v in descs.items()},
        "n_holes": len(arrays["num"]),
        "qv_length": qv_len,
        "selected": picks,
        "selected_values": sum(p["num_event"] for p in picks),
        "last_selected_hole": picks[-1]["hole_number"],
        "series": {
            sid: {"chunk_count": len(c), "chunk_bytes": sum(x[2] for x in c), "chunk_list_sha256": chunk_list_sha256(c)}
            for sid, c in chunk_lists.items()
        },
    }


def pin_check(result, pins):
    """pins: dict of key -> expected string (keys like 'selected_values',
    'deletion_qv_u8.chunk_list_sha256')."""
    for key, want in pins.items():
        if want in (None, ""):
            continue
        if "." in key:
            sid, field = key.split(".", 1)
            got = result["series"][sid][field]
        else:
            got = result[key]
        if str(got) != str(want):
            raise SystemExit(f"pin mismatch {key}: got {got} want {want}")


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


def load_pins(a):
    pins = {"selected_values": a.selected_values, "last_selected_hole": a.last_selected_hole}
    for item in a.pin or []:
        k, v = item.split("=", 1)
        pins[k] = v
    return pins


def cmd_need(a):
    store_dir = Path(a.store)
    store_dir.mkdir(parents=True, exist_ok=True)
    try:
        result = plan(store_dir, a.size, decode=True, need_chunks=not a.metadata_only, movie=a.movie)
    except H.Need as need:
        ranges = coalesce(need.ranges, H.RangeStore(store_dir, a.size))
        write_config(Path(a.config), a.url, store_dir, ranges)
        print(f"need ranges={len(ranges)} bytes={sum(r[1] for r in ranges)}")
        return EXIT_NEED
    pin_check(result, load_pins(a))
    Path(a.plan).write_text(json.dumps(result, indent=1) + "\n")
    ser = " ".join(f"{sid}:chunks={v['chunk_count']},bytes={v['chunk_bytes']},sha={v['chunk_list_sha256']}"
                   for sid, v in result["series"].items())
    print(f"complete holes={result['n_holes']} selected={len(result['selected'])} "
          f"values={result['selected_values']} last_hole={result['last_selected_hole']} {ser}")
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
    n.add_argument("--movie")
    n.add_argument("--selected_values")
    n.add_argument("--last_selected_hole")
    n.add_argument("--pin", action="append", help="series pin, e.g. deletion_qv_u8.chunk_list_sha256=<hex>")
    n.add_argument("--metadata-only", action="store_true", help="probe mode: stop once the chunk lists are known")
    c = sub.add_parser("commit")
    c.add_argument("--store", required=True)
    a = ap.parse_args()
    return cmd_need(a) if a.cmd == "need" else cmd_commit(a)


if __name__ == "__main__":
    sys.exit(main())
