"""Build WSDOT mainline loop-day scan-count samples (local files only).

usage: build.py <DATA_ROOT>

Streams each daily member with Info-ZIP `unzip -p` (members are ZIP method 9,
Deflate64), parses mainline rows with loopday.parse_member, applies the
loop-day QC of loopday.evaluate, and writes each kept loop-day as 4,320
little-endian uint16 values (time order 00:00:00 .. 23:59:40).
"""

import csv
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import zipfile
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import loopday  # noqa: E402
import pins  # noqa: E402


def fail(msg):
    print("build FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_loops(dl):
    path = os.path.join(dl, pins.ARCHIVES["loops_info"][1])
    with zipfile.ZipFile(path) as z:
        text = z.read("LoopsInfo.csv").decode("ascii")
    info = {}
    for r in csv.DictReader(io.StringIO(text)):
        info[r["LOOPID"].strip()] = {
            "cabinet": r["WSDOTCAB"].strip(), "loop_name": r["LOOPNAME"].strip(),
            "direction": r["DIRECTION"].strip(), "lane": int(r["LANE"]),
            "looptype": r["LOOPTYPE"].strip(), "type": r["Type"].strip(),
            "is_hov": r["isHOV"].strip()}
    main = {k for k, v in info.items()
            if (v["looptype"], v["type"], v["is_hov"]) ==
            (pins.MAINLINE_LOOPTYPE, pins.MAINLINE_TYPE, pins.MAINLINE_ISHOV)}
    if len(main) != pins.EXPECTED_MAINLINE_LOOPS:
        fail("mainline loop count %d != pinned %d" % (len(main), pins.EXPECTED_MAINLINE_LOOPS))
    return info, main


def stream_member(zip_path, member):
    proc = subprocess.Popen(["unzip", "-p", zip_path, member],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, bufsize=1 << 20)
    return proc


def new_stats():
    return {"days": {}, "reasons_total": Counter(), "mult3_hist_pre_class": Counter(),
            "per_loop_class_days": defaultdict(Counter), "near_dups": [],
            "max_kept_near_dup_share": {"share": 0.0}, "coarse_lattice": []}


def select_day(date, loops, info, stats, reasons):
    """Apply loop-day QC, then byte-identical and same-cabinet/direction
    partial-copy rejection in ascending LOOPID order. Yields
    (lid, LoopDay, metrics, little-endian bytes, sha256) for kept loop-days and
    counts rejections in `reasons`."""
    seen_digests = set()
    kept_by_group = {}
    for lid in sorted(loops):
        ld = loops[lid]
        reason, m = loopday.evaluate(ld)
        if "mult3_share_nonzero" in m:
            b = min(19, int(m["mult3_share_nonzero"] * 20))
            stats["mult3_hist_pre_class"]["%.2f" % (b / 20)] += 1
            cls = {"lattice3_class": "lattice3", "coarse_lattice": "coarse"}.get(reason, "60hz")
            stats["per_loop_class_days"][lid][cls] += 1
        if reason == "coarse_lattice":
            stats["coarse_lattice"].append({
                "date": date, "loop_id": lid,
                "mult21_share_nonzero": round(m["mult21_share_nonzero"], 6),
                "mod7_01_share_nonzero": round(m["mod7_01_share_nonzero"], 6),
                "dip_fraction": round(m["dip_fraction"], 6),
                "dip_eligible": m["dip_eligible"], "dip_count": m["dip_count"]})
        if reason is not None:
            reasons[reason] += 1
            continue
        blob = ld.scan.tobytes() if sys.byteorder == "little" else _swap(ld.scan)
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen_digests:
            # byte-identical to a lower LOOPID the same day (duplicated feed)
            reasons["duplicate_of_lower_loopid"] += 1
            continue
        seen_digests.add(digest)
        li = info[str(lid)]
        group = kept_by_group.setdefault((li["cabinet"], li["direction"]), [])
        worst, worst_lid = 0.0, None
        for (lid2, arr2) in group:
            sh = loopday.near_dup_share(ld.scan, arr2)
            if sh > worst:
                worst, worst_lid = sh, lid2
        if worst > pins.MAX_NEAR_DUP_SHARE:
            # partial copy of a lower LOOPID at the same cabinet/direction
            reasons["near_duplicate_of_lower_loopid"] += 1
            stats["near_dups"].append({"date": date, "loop_id": lid, "of_loop_id": worst_lid,
                                       "share": round(worst, 6)})
            continue
        group.append((lid, ld.scan))
        if worst > stats["max_kept_near_dup_share"]["share"]:
            stats["max_kept_near_dup_share"] = {"share": round(worst, 6), "date": date,
                                                "loop_id": lid, "of_loop_id": worst_lid}
        yield lid, ld, m, blob, digest


def main():
    data_root = sys.argv[1]
    did, sid = pins.DATASET_ID, pins.SERIES_ID
    dl = os.path.join(data_root, "downloads", did)
    out_dir = os.path.join(data_root, "samples", did, sid)
    idx_dir = os.path.join(data_root, "index", did)
    filt_dir = os.path.join(data_root, "filtered", did)
    for k in pins.ARCHIVES:
        p = os.path.join(dl, pins.ARCHIVES[k][1])
        if not os.path.isfile(p) or os.path.getsize(p) != pins.ARCHIVES[k][2]:
            fail("missing or wrong-size %s; run download.sh" % p)
    info, mainline = load_loops(dl)
    shutil.rmtree(os.path.join(data_root, "samples", did), ignore_errors=True)
    os.makedirs(out_dir)
    os.makedirs(idx_dir, exist_ok=True)
    os.makedirs(filt_dir, exist_ok=True)

    rows = []
    stats = new_stats()
    for key in pins.RAW_KEYS:
        zpath = os.path.join(dl, pins.ARCHIVES[key][1])
        for (member, _m, _cs, usize, _crc, _off) in pins.MEMBERS[key]:
            date = pins.member_date(member)
            proc = stream_member(zpath, member)
            loops, line_stats = loopday.parse_member(proc.stdout, date, mainline)
            proc.stdout.close()
            err = proc.stderr.read().decode("utf-8", "replace")
            if proc.wait() != 0:
                fail("unzip -p %s %s exited %d: %s" % (zpath, member, proc.returncode, err[-500:]))
            reasons = Counter()
            reasons["absent"] = len(mainline) - len(loops)
            kept = 0
            for (lid, ld, m, blob, digest) in select_day(date, loops, info, stats, reasons):
                kept += 1
                reasons["kept"] += 1
                li = info[str(lid)]
                name = "%s_loop%04d.bin" % (date, lid)
                with open(os.path.join(out_dir, name), "wb") as f:
                    f.write(blob)
                rows.append({
                    "dataset_id": did, "series_id": sid,
                    "sample_path": "samples/%s/%s/%s" % (did, sid, name),
                    "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
                    "element_size_bytes": 2, "sample_size_bytes": len(blob),
                    "value_count": len(ld.scan), "min": m["min"], "max": m["max"],
                    "sha256": digest,
                    "date": date, "loop_id": lid, "loop_name": li["loop_name"],
                    "cabinet": li["cabinet"], "direction": li["direction"], "lane": li["lane"],
                    "flagged_rows": m["flagged_rows"],
                    "zero_share": round(m["zero_share"], 6),
                    "mult3_share_nonzero": round(m["mult3_share_nonzero"], 6),
                    "mult21_share_nonzero": round(m["mult21_share_nonzero"], 6),
                    "mod7_01_share_nonzero": round(m["mod7_01_share_nonzero"], 6),
                    "dip_fraction": round(m["dip_fraction"], 6),
                })
            stats["days"][date] = {"lines": line_stats["lines"],
                                   "mainline_rows": line_stats["mainline_rows"],
                                   "mainline_loops_present": len(loops),
                                   "reasons": dict(reasons)}
            stats["reasons_total"].update(reasons)
            print("day %s lines=%d mainline_loops=%d kept=%d reasons=%s" % (
                date, line_stats["lines"], len(loops), kept,
                json.dumps({k: v for k, v in sorted(reasons.items())})), flush=True)

    rows.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")

    per_loop = stats.pop("per_loop_class_days")
    mixed = {str(k): dict(v) for k, v in per_loop.items() if len(v) > 1}
    near_dups = stats.pop("near_dups")
    max_kept_nd = stats.pop("max_kept_near_dup_share")
    coarse = stats.pop("coarse_lattice")
    lat_only = sum(1 for v in per_loop.values() if set(v) == {"lattice3"})
    hz_only = sum(1 for v in per_loop.values() if set(v) == {"60hz"})
    evaluated = sum(v for k, v in stats["reasons_total"].items() if k != "absent")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    dip_hist = Counter()
    for r in rows:
        b = min(19, int(r["dip_fraction"] * 20))
        dip_hist["%.2f" % (b / 20)] += 1
    max_dip = max(rows, key=lambda r: (r["dip_fraction"], r["sample_path"])) if rows else None
    summary = {
        "dataset_id": did, "series_id": sid,
        "sample_count": len(rows), "total_size_bytes": total_bytes,
        "value_count": sum(r["value_count"] for r in rows),
        "loop_days_evaluated": evaluated,
        "pass_rate_of_evaluated": (len(rows) / evaluated) if evaluated else 0.0,
        "distinct_loops_kept": len({r["loop_id"] for r in rows}),
        "days_with_samples": len({r["date"] for r in rows}),
        "reasons_total": dict(stats["reasons_total"]),
        "mult3_share_hist_of_loop_days_reaching_class_test": dict(sorted(stats["mult3_hist_pre_class"].items())),
        "loops_class_60hz_only": hz_only, "loops_class_lattice3_only": lat_only,
        "loops_class_mixed_across_days": mixed,
        "coarse_lattice_rejects": coarse,
        "coarse_lattice_reject_loops": dict(Counter(str(c["loop_id"]) for c in coarse)),
        "dip_fraction_hist_of_kept_0.05_bins": dict(sorted(dip_hist.items())),
        "max_dip_fraction_among_kept": ({"dip_fraction": max_dip["dip_fraction"], "date": max_dip["date"],
                                         "loop_id": max_dip["loop_id"]} if max_dip else None),
        "kept_dip_fraction_ge_0.10": {
            "loop_days": sum(1 for r in rows if r["dip_fraction"] >= 0.10),
            "loops": dict(sorted(Counter("%d:%s" % (r["loop_id"], r["cabinet"]) for r in rows
                                         if r["dip_fraction"] >= 0.10).items()))},
        "near_duplicate_rejects": near_dups,
        "max_near_dup_share_among_kept": max_kept_nd,
        "kept_by_lane": dict(Counter(str(r["lane"]) for r in rows)),
        "kept_by_direction": dict(Counter(r["direction"] for r in rows)),
        "days": stats["days"],
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(summary, f, indent=1, sort_keys=True)
    if not rows:
        fail("no loop-day passed QC")
    print("build summary samples=%d bytes=%d loops=%d days=%d pass_rate=%.4f 60hz_loops=%d lattice3_loops=%d mixed=%d" % (
        len(rows), total_bytes, summary["distinct_loops_kept"], summary["days_with_samples"],
        summary["pass_rate_of_evaluated"], hz_only, lat_only, len(mixed)))
    print("reasons_total " + json.dumps(dict(sorted(stats["reasons_total"].items()))))


def _swap(arr):
    a = arr.__copy__()
    a.byteswap()
    return a.tobytes()


if __name__ == "__main__":
    main()
