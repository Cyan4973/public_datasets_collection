"""Build float64 Y-axis rate-gyro samples, one per traverse run (local files only).

usage: build.py <data_root> <recipe_dir>
"""
import hashlib
import json
import multiprocessing
import os
import struct
import sys
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gyro_common as gc  # noqa: E402
import gyro_text  # noqa: E402
import zipcd  # noqa: E402

DATA_ROOT = RECIPE_DIR = None


def work(job):
    date, ordinal, m, dl_dir, sample_path = job
    raw = open(os.path.join(dl_dir, date, "gyro", m["member_id"] + ".deflate"), "rb").read()
    ent = {"name": m["name"], "method": 8, "csize": m["csize"], "usize": m["usize"], "crc32": m["crc32"]}
    text = zipcd.inflate_member(raw, ent)
    vals = gyro_text.parse_gyro_y(text)
    if len(vals) < 1000:
        raise SystemExit("FATAL: %s %s has only %d rows" % (date, m["member_id"], len(vals)))
    blob = struct.pack("<%dd" % len(vals), *vals)
    tmp = sample_path + ".tmp"
    with open(tmp, "wb") as f:
        f.write(blob)
    os.replace(tmp, sample_path)
    stored = struct.unpack("<%dd" % len(vals), blob)
    codes = [round(v / gc.STEP) for v in stored]
    f32 = sum(1 for v in stored if struct.unpack("<f", struct.pack("<f", v))[0] == v)
    negz = sum(1 for v in stored if v == 0.0 and struct.pack("<d", v)[7] & 0x80)
    return {
        "date": date, "folder_ordinal": ordinal, "member_id": m["member_id"], "member": m["name"],
        "value_count": len(vals), "bytes": len(blob), "sha256": hashlib.sha256(blob).hexdigest(),
        "min": min(stored), "max": max(stored), "distinct": len(set(stored)),
        "code_min": min(codes), "code_max": max(codes), "f32_exact": f32, "negative_zero": negz,
        "zlib6_ratio": round(len(blob) / len(zlib.compress(blob, 6)), 3),
    }


def main():
    data_root, recipe_dir = sys.argv[1], sys.argv[2]
    dl_dir = os.path.join(data_root, "downloads", gc.DATASET_ID)
    out_dir = os.path.join(data_root, "samples", gc.DATASET_ID, gc.SERIES_ID)
    idx_dir = os.path.join(data_root, "index", gc.DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", gc.DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    jobs = []
    for s in gc.load_sources(recipe_dir):
        mem = gc.load_members(os.path.join(dl_dir, s["date"], "members.tsv"))
        if len(mem) != gc.MEMBERS_PER_ZIP:
            raise SystemExit("FATAL: %s has %d members" % (s["date"], len(mem)))
        for m in sorted(mem, key=lambda m: m["member_id"]):
            name = gc.sample_name(s["date"], m["member_id"])
            jobs.append((s["date"], s["folder_ordinal"], m, dl_dir, os.path.join(out_dir, name + ".bin")))
    expected_files = {os.path.basename(j[4]) for j in jobs}
    for f in os.listdir(out_dir):
        if f not in expected_files:
            os.remove(os.path.join(out_dir, f))  # stale output from an earlier build
    workers = max(1, min(16, (os.cpu_count() or 2) - 1))
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        stats = pool.map(work, jobs, chunksize=4)
    rows = []
    for (date, _o, m, _d, path), st in zip(jobs, stats):
        rel = os.path.relpath(path, data_root)
        direction, run, speed = m["member_id"].split("_")
        rows.append({
            "dataset_id": gc.DATASET_ID, "series_id": gc.SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 8, "sample_size_bytes": st["bytes"], "value_count": st["value_count"],
            "min": st["min"], "max": st["max"], "date": date, "folder_ordinal": st["folder_ordinal"],
            "direction": direction, "run": int(run[3:]), "speed": speed, "source_member": m["name"],
            "sha256": st["sha256"],
        })
    with open(os.path.join(idx_dir, "samples.jsonl.tmp"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(os.path.join(idx_dir, "samples.jsonl.tmp"), os.path.join(idx_dir, "samples.jsonl"))
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=0)
    n = sum(s["value_count"] for s in stats)
    tot = sum(s["bytes"] for s in stats)
    f32 = sum(s["f32_exact"] for s in stats)
    negz = sum(s["negative_zero"] for s in stats)
    shares = sorted(s["f32_exact"] / s["value_count"] for s in stats)
    by_speed = {}
    for r, s in zip(rows, stats):
        by_speed.setdefault(r["speed"], []).append(s)
    print("build: samples=%d values=%d bytes=%d" % (len(rows), n, tot))
    print("f32-exact share overall=%.5f per-sample median=%.5f max=%.5f; negative zeros=%d"
          % (f32 / n, shares[len(shares) // 2], shares[-1], negz))
    print("LSB code range overall [%d, %d]; value range [%.17g, %.17g]"
          % (min(s["code_min"] for s in stats), max(s["code_max"] for s in stats),
             min(s["min"] for s in stats), max(s["max"] for s in stats)))
    for sp, ss in sorted(by_speed.items()):
        print("  speed=%s samples=%d rows=[%d,%d] distinct median=%d zlib6 median=%.2f"
              % (sp, len(ss), min(x["value_count"] for x in ss), max(x["value_count"] for x in ss),
                 sorted(x["distinct"] for x in ss)[len(ss) // 2], sorted(x["zlib6_ratio"] for x in ss)[len(ss) // 2]))


if __name__ == "__main__":
    main()
