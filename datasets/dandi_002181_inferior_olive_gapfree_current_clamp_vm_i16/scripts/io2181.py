#!/usr/bin/env python3
"""DANDI:002181 gap-free current-clamp Vm recipe tool (pure stdlib).

  selftest                                   ABF2 parser + de-interleave self-test
  check-metadata --download-dir D --selection S
  check-file FILE --path P --selection S     header/layout check of one .abf
  build --data-root R --selection S          emit samples + index
"""
import argparse
import array
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abf2  # noqa: E402
from discover import header_verdict  # noqa: E402

DATASET_ID = "dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16"
SERIES_ID = "current_clamp_vm_i16"
MV_PER_CODE = 10.0 / 32768 / 0.01
# Full-trace quality rules (verify_samples.py re-implements the same numbers).
MIN_VM_VALUES = 1_000_000
RAIL_CODE = 32700
MAX_RAIL_FRACTION = 0.001
MIN_DISTINCT = 50
MAX_MODE_SHARE = 0.5
VM_BAND_MV = (-85.0, -25.0)
HEADER_READ = 65536


def load_selection(path):
    with open(path) as f:
        cols = f.readline().rstrip("\n").split("\t")
        rows = [dict(zip(cols, line.rstrip("\n").split("\t"))) for line in f if line.strip()]
    for r in rows:
        for k in ("size_bytes", "data_offset", "data_count", "vm_count"):
            r[k] = int(r[k])
    return rows


def local_name(row):
    return row["path"].replace("/", "__")


def sample_name(row):
    return "%s__%s__%s.bin" % (row["subject"], row["session"],
                               os.path.splitext(os.path.basename(row["path"]))[0])


def check_header(buf, row, file_size):
    h = abf2.parse_header(buf)
    r = header_verdict(h)
    if r is not None:
        raise SystemExit("header check failed for %s: %s" % (row["path"], r))
    if h["data_offset"] != row["data_offset"] or h["data_count"] != row["data_count"]:
        raise SystemExit("data section moved for %s" % row["path"])
    if h["adcs"][0]["name"] != row["vm_channel"]:
        raise SystemExit("Vm channel name changed for %s" % row["path"])
    if h["data_offset"] + 2 * h["data_count"] > file_size:
        raise SystemExit("data section truncated for %s" % row["path"])
    if abs(abf2.mv_per_code(h) - MV_PER_CODE) > 1e-6:
        raise SystemExit("mV/code differs for %s" % row["path"])
    return h


def quality(vm):
    """Return (stats, reason-or-None) for a Vm int16 array."""
    n = len(vm)
    c = collections.Counter(vm)
    rail = sum(v for k, v in c.items() if abs(k) >= RAIL_CODE)
    mode_code, mode_n = c.most_common(1)[0]
    acc = 0
    median = None
    for k in sorted(c):
        acc += c[k]
        if acc * 2 >= n:
            median = k
            break
    st = {"vm_count": n, "min_code": min(c), "max_code": max(c), "distinct": len(c),
          "rail_count": rail, "mode_code": mode_code, "mode_share": round(mode_n / n, 6),
          "median_code": median, "median_mv": round(median * MV_PER_CODE, 3)}
    if n < MIN_VM_VALUES:
        return st, "short"
    if len(c) == 1:
        return st, "constant"
    if rail > MAX_RAIL_FRACTION * n:
        return st, "railed"
    if len(c) < MIN_DISTINCT:
        return st, "too_few_distinct_codes"
    if mode_n > MAX_MODE_SHARE * n:
        return st, "dominant_code"
    if not (VM_BAND_MV[0] <= median * MV_PER_CODE <= VM_BAND_MV[1]):
        return st, "median_vm_out_of_band"
    return st, None


def deinterleave_vm(path, h):
    data = array.array("h")
    with open(path, "rb") as f:
        f.seek(h["data_offset"])
        data.frombytes(f.read(2 * h["data_count"]))
    if len(data) != h["data_count"]:
        raise SystemExit("short data read in %s" % path)
    if sys.byteorder != "little":
        raise SystemExit("build assumes a little-endian host (array('h') byte order)")
    return data[0::h["n_adc"]]


def selftest():
    abf2.selftest()
    import random
    rnd = random.Random(2181)
    vals = []
    vm_ref = []
    for k in range(1_000_100):
        v = -1600 + int(40 * rnd.random()) + (k // 50000)
        vm_ref.append(v)
        vals += [v, rnd.randint(-200, 200)]
    buf = abf2.build_synthetic([("Vm_1_prim", "mV", 0.01), ("Im_1_sec", "pA", 0.0005)], vals,
                               protocol_path="C:\\p\\dumperModeRecording_ch1_currentClamp.pro")
    tmp = "/tmp/autocollect/%s_selftest.abf" % DATASET_ID
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as f:
        f.write(buf)
    h = abf2.parse_header(buf[:HEADER_READ])
    assert header_verdict(h) is None, header_verdict(h)
    vm = deinterleave_vm(tmp, h)
    assert list(vm) == vm_ref
    st, reason = quality(vm)
    assert reason is None, (st, reason)
    st, reason = quality(array.array("h", [5] * 1_000_001))
    assert reason == "constant"
    bad = array.array("h", vm_ref)
    for i in range(0, 5000):
        bad[i] = 32767
    assert quality(bad)[1] == "railed"
    near0 = array.array("h", [x + 1600 for x in vm_ref])
    assert quality(near0)[1] == "median_vm_out_of_band"
    os.remove(tmp)
    print("io2181 selftest ok")


def cmd_check_metadata(args):
    d = args.download_dir
    v = json.load(open(os.path.join(d, "metadata", "dandiset_version.json")))
    if "spdx:CC-BY-4.0" not in v.get("license", []):
        raise SystemExit("license is not CC-BY-4.0: %r" % v.get("license"))
    if not any(a.get("status") == "dandi:OpenAccess" for a in v.get("access", [])):
        raise SystemExit("dandiset not OpenAccess")
    if v.get("identifier") != "DANDI:002181":
        raise SystemExit("unexpected identifier %r" % v.get("identifier"))
    rows = load_selection(args.selection)
    for r in rows:
        m = json.load(open(os.path.join(d, "metadata", "asset_%s.json" % r["asset_id"])))
        sha = m.get("digest", {}).get("dandi:sha2-256")
        if sha != r["sha256"] or m.get("contentSize") != r["size_bytes"] or m.get("path") != r["path"]:
            raise SystemExit("asset record differs from pin for %s" % r["path"])
        if not any(a.get("status") == "dandi:OpenAccess" for a in m.get("access", [])):
            raise SystemExit("asset not OpenAccess: %s" % r["path"])
        if not any(r["blob_id"] in u for u in m.get("contentUrl", [])):
            raise SystemExit("asset contentUrl lacks pinned blob for %s" % r["path"])
    print("metadata ok license=CC-BY-4.0 access=OpenAccess assets=%d" % len(rows))


def cmd_check_file(args):
    rows = {r["path"]: r for r in load_selection(args.selection)}
    row = rows[args.path]
    size = os.path.getsize(args.file)
    if size != row["size_bytes"]:
        raise SystemExit("size mismatch for %s" % args.path)
    with open(args.file, "rb") as f:
        buf = f.read(HEADER_READ)
    check_header(buf, row, size)
    print("header ok %s" % args.path)


def cmd_build(args):
    root = args.data_root
    rows = load_selection(args.selection)
    abf_dir = os.path.join(root, "downloads", DATASET_ID, "abf")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        os.remove(os.path.join(out_dir, name))
    index, facts = [], []
    seen = {}
    total_vals = 0
    for r in rows:
        src = os.path.join(abf_dir, local_name(r))
        size = os.path.getsize(src)
        with open(src, "rb") as f:
            buf = f.read(HEADER_READ)
        h = check_header(buf, r, size)
        vm = deinterleave_vm(src, h)
        if len(vm) != r["vm_count"]:
            raise SystemExit("Vm count mismatch %s" % r["path"])
        st, reason = quality(vm)
        if reason is not None:
            raise SystemExit("pinned file %s fails quality rule %s: %r" % (r["path"], reason, st))
        raw = vm.tobytes()
        digest = hashlib.sha256(raw).hexdigest()
        if digest in seen:
            raise SystemExit("duplicate Vm trace %s == %s" % (r["path"], seen[digest]))
        seen[digest] = r["path"]
        name = sample_name(r)
        with open(os.path.join(out_dir, name + ".part"), "wb") as f:
            f.write(raw)
        os.replace(os.path.join(out_dir, name + ".part"), os.path.join(out_dir, name))
        total_vals += len(vm)
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, name),
            "numeric_kind": "int", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(raw), "value_count": len(vm),
            "min_value": st["min_code"], "max_value": st["max_code"],
            "source_path": r["path"], "asset_id": r["asset_id"], "subject": r["subject"],
            "session": r["session"], "vm_channel": r["vm_channel"],
            "sample_interval_us": 50.0, "mv_per_code": MV_PER_CODE, "sha256": digest,
        })
        facts.append(dict(st, path=r["path"], asset_id=r["asset_id"], creator=h["creator"],
                          protocol=r["protocol"], adc_names=[a["name"] for a in h["adcs"]],
                          adc_units=[a["units"] for a in h["adcs"]],
                          telegraph_filter_hz=h["adcs"][0]["telegraph_filter"],
                          start_date=h["start_date"]))
        print("sample %s values=%d median_mv=%.2f distinct=%d rail=%d"
              % (name, len(vm), st["median_mv"], st["distinct"], st["rail_count"]))
    with open(os.path.join(idx_dir, "samples.jsonl.part"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.part"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(flt_dir, "vm_trace_facts.jsonl"), "w") as f:
        for row in facts:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    print("build_summary samples=%d values=%d bytes=%d" % (len(index), total_vals, 2 * total_vals))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("file", nargs="?")
    ap.add_argument("--download-dir")
    ap.add_argument("--selection")
    ap.add_argument("--path")
    ap.add_argument("--data-root")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-metadata":
        cmd_check_metadata(args)
    elif args.cmd == "check-file":
        cmd_check_file(args)
    elif args.cmd == "build":
        cmd_build(args)
    else:
        raise SystemExit("unknown command " + args.cmd)


if __name__ == "__main__":
    main()
