"""aws_ideam_munchique_sigmet_sqi_u8: payload check and build.

  sqi_tool.py check <file> <key>     download-time semantic check
  sqi_tool.py build --data-root D --recipe-dir R

Pure standard library. The decoder lives in iris_raw.py; verify_sqi.py uses
an independent decoder.
"""
import argparse
import collections
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import iris_raw as ir  # noqa: E402

DATASET_ID = "aws_ideam_munchique_sigmet_sqi_u8"
SERIES_ID = "munchique_preca_sqi_u8"
VALUES = 4 * ir.NRAYS * ir.NBINS  # 1,075,680
# Exclusion rules (deterministic, mirrored in verify_sqi.py):
MAX_ZERO_FRACTION = 0.01     # code 0 = no data; complete volumes have ~0
MIN_DISTINCT_CODES = 64
# No-echo volumes: some volumes hold receiver noise only (no precipitation and
# not even ground clutter: ~80-100 distinct codes, ~0.01% of bins at SQI >= 0.5),
# i.e. the transmitter was not radiating. Operating volumes have >= 0.37% of bins
# at code >= 64 (SQI >= 0.50); the threshold sits inside the observed gap.
ECHO_CODE = 64
MIN_ECHO_FRACTION = 0.001


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as f:
        head = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return rows


def volume_name(key):
    return key.rsplit("/", 1)[-1].split(".", 1)[0]  # CEMyymmddHHMMSS


def decode_file(path, key):
    b = open(path, "rb").read()
    h = ir.parse_headers(b)
    ok, why = ir.header_matches(h, len(b))
    if not ok:
        raise ValueError(f"{key}: header mismatch: {why}")
    stem = volume_name(key)
    y, mo, d, sec = h["volume_start"]
    want = f"CEM{y % 100:02d}{mo:02d}{d:02d}{sec // 3600:02d}{sec // 60 % 60:02d}{sec % 60:02d}"
    if stem != want:
        raise ValueError(f"{key}: volume start {want} does not match file name")
    # per-sweep header consistency
    angles = []
    for sweep_no, payload in ir.iter_sweeps(b):
        hdrs, _ = ir.decode_sweep(payload)
        types = [x["data_type"] for x in hdrs]
        if types != ir.PINNED["mask_types"]:
            raise ValueError(f"{key}: sweep {sweep_no} data types {types}")
        sq = hdrs[types.index(ir.SQI_TYPE)]
        if sq["bits"] != 8 or sq["rays_expected"] != ir.NRAYS:
            raise ValueError(f"{key}: sweep {sweep_no} SQI header {sq}")
        angles.append(sq["fixed_angle_deg"])
    if len(angles) != 4:
        raise ValueError(f"{key}: {len(angles)} sweeps")
    vals, stats = ir.extract_type8(b, ir.SQI_TYPE, ir.NBINS, ir.NRAYS)
    if len(vals) != VALUES:
        raise ValueError(f"{key}: {len(vals)} values")
    return h, vals, stats, angles


def quality(vals, stats):
    c = collections.Counter(vals)
    zero = c.get(0, 0) / len(vals)
    reasons = []
    if stats["missing_rays"] or stats["short_rays"]:
        reasons.append(f"missing_rays={stats['missing_rays']} short_rays={stats['short_rays']}")
    if zero > MAX_ZERO_FRACTION:
        reasons.append(f"zero_fraction={zero:.4f}")
    if len(c) < MIN_DISTINCT_CODES:
        reasons.append(f"distinct_codes={len(c)}")
    echo = sum(v for k, v in c.items() if k >= ECHO_CODE) / len(vals)
    if echo < MIN_ECHO_FRACTION:
        reasons.append(f"no_echo echo_fraction={echo:.6f}")
    top_code, top_n = c.most_common(1)[0]
    return reasons, dict(zero_fraction=round(zero, 6), distinct_codes=len(c),
                         echo_fraction=round(echo, 6), top_code=top_code, top_fraction=round(top_n / len(vals), 6),
                         mean_code=round(sum(k * v for k, v in c.items()) / len(vals), 4))


def cmd_check(args):
    h, vals, stats, angles = decode_file(args.path, args.key)
    reasons, q = quality(vals, stats)
    print(json.dumps(dict(key=args.key, stats=stats, quality=q, flags=reasons)))


def cmd_build(args):
    root = args.data_root
    src_dir = os.path.join(root, "downloads", DATASET_ID, "volumes")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    rows = read_sources(args.recipe_dir)
    index = []
    excluded = []
    seen = {}
    for r in rows:
        key = r["key"]
        path = os.path.join(src_dir, key.rsplit("/", 1)[-1])
        h, vals, stats, angles = decode_file(path, key)
        reasons, q = quality(vals, stats)
        digest = hashlib.sha256(vals).hexdigest()
        if digest in seen:
            reasons.append(f"duplicate_of={seen[digest]}")
        if reasons:
            excluded.append(dict(key=key, reasons=reasons, **q))
            print(f"exclude {key}: {'; '.join(reasons)}", flush=True)
            continue
        seen[digest] = key
        name = volume_name(key)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name + ".bin")
        with open(os.path.join(root, rel), "wb") as f:
            f.write(vals)
        index.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
            numeric_kind="uint", bit_width=8, endianness="little",
            element_size_bytes=1, sample_size_bytes=len(vals), value_count=len(vals),
            shape=[4, ir.NRAYS, ir.NBINS], axes=["sweep", "ray", "range_bin"],
            min=min(vals), max=max(vals), sha256=digest,
            source_key=key, source_md5=r["md5"], volume_start_utc=r["volume_start_utc"],
            target=r["target"], elevations_deg=angles, **q))
        if len(index) % 20 == 0:
            print(f"progress samples={len(index)}", flush=True)
    if len(index) < int(os.environ.get("SQI_MIN_SAMPLES", "20")):
        raise SystemExit(f"only {len(index)} samples survived; refusing")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    total = sum(x["sample_size_bytes"] for x in index)
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(dict(sources=len(rows), samples=len(index), total_size_bytes=total,
                       excluded=excluded), f, indent=1)
    print(f"build samples={len(index)} excluded={len(excluded)} total_bytes={total}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("path")
    c.add_argument("key")
    b = sub.add_parser("build")
    b.add_argument("--data-root", required=True)
    b.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    {"check": cmd_check, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
