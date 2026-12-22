#!/usr/bin/env python3
"""Build helpers for ccrs_modis_canada_snow_grain_size_1km_um_i16.

  check-rights YAML                 AWS registry entry still grants CC BY 4.0
  check-listing PLAN META_DIR       pinned keys still listed with same ETag/size
  build PLAN DOWNLOAD_DIR DATA_ROOT decode IFD 0 of every pinned file -> samples
"""
import json
import os
import re
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ccrs_cog  # noqa: E402

DATASET_ID = "ccrs_modis_canada_snow_grain_size_1km_um_i16"
SERIES_ID = "snow_grain_size_um_i16"
MAX_ZERO_SHARE = 0.80      # files at or above this zero share are dropped
VALID_MIN, VALID_MAX = 1, 2600  # micrometres; probe max 2499, GDAL stats max <= 2500
MIN_DISTINCT = 500
MIN_GT255_SHARE_OF_VALID = 0.30


def read_plan(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def check_rights(path):
    text = open(path, encoding="utf-8", errors="replace").read()
    need = ["Creative Commons BY 4.0", "creativecommons.org/licenses/by/4.0",
            "arn:aws:s3:::ccrs-modis-albedo", "Canada Centre for Remote Sensing"]
    missing = [n for n in need if n not in text]
    lic = [ln for ln in text.splitlines() if ln.startswith("License:")]
    if missing or not lic:
        raise SystemExit("FATAL: registry entry lacks %r" % (missing or ["License:"]))
    print("rights ok: %s" % lic[0].strip())


def check_listing(plan_path, meta_dir):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import discover
    rows = read_plan(plan_path)
    listings = {}
    for r in rows:
        y = r["key"].split("/")[0]
        if y not in listings:
            listings[y] = discover.parse_listing(os.path.join(meta_dir, "list_%s.xml" % y))
        got = listings[y].get(r["key"])
        if got is None:
            raise SystemExit("FATAL: %s no longer listed" % r["key"])
        lm, etag, size = got
        if etag != r["etag"] or size != int(r["size_bytes"]):
            raise SystemExit("FATAL: %s changed upstream (etag %s size %d, pinned %s %s; "
                             "listed LastModified %s) - producer reprocessed; re-run discover.sh "
                             "and review" % (r["key"], etag, size, r["etag"], r["size_bytes"], lm))
    print("listing ok: %d pinned objects unchanged across %d year prefixes" % (len(rows), len(listings)))


def gdal_stats(ifd0):
    meta = ifd0.get(42112, b"").decode("utf-8", "replace")
    out = {}
    for name in ("MAXIMUM", "MINIMUM", "MEAN", "STDDEV", "APPROXIMATE"):
        m = re.search(r'name="STATISTICS_%s" sample="0">([^<]+)<' % name, meta)
        if m:
            out[name] = m.group(1)
    return out


def check_sample(grid, ifd0, name):
    """Shared content policy (mirrored independently in verify_samples.py)."""
    st = ccrs_cog.value_stats(grid)
    if st["negative_count"]:
        raise SystemExit("FATAL: %s has %d negative values (not seen in probes; document before use)"
                         % (name, st["negative_count"]))
    if st["max"] > VALID_MAX:
        raise SystemExit("FATAL: %s max %d above %d um (possible fill code; document before use)"
                         % (name, st["max"], VALID_MAX))
    gs = gdal_stats(ifd0)
    if gs.get("APPROXIMATE") != "NO":
        raise SystemExit("FATAL: %s lacks exact GDAL statistics" % name)
    mean, sd = st["mean"], st["stddev"]
    if (int(gs["MAXIMUM"]) != st["max"] or int(gs["MINIMUM"]) != st["min"]
            or abs(float(gs["MEAN"]) - mean) > 1e-6 * max(1.0, mean)
            or abs(float(gs["STDDEV"]) - sd) > 1e-6 * max(1.0, sd)):
        raise SystemExit("FATAL: %s decode disagrees with embedded exact GDAL statistics %r "
                         "(min %d max %d mean %.9f sd %.9f)" % (name, gs, st["min"], st["max"], mean, sd))
    st["gdal_statistics"] = gs
    return st


def build(plan_path, download_dir, data_root):
    rows = read_plan(plan_path)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    index_rows = []
    stats = []
    dropped = []
    for r in rows:
        src = os.path.join(download_dir, "tif", os.path.basename(r["key"]))
        grid, ifds = ccrs_cog.decode_ifd0(src)
        name = os.path.basename(r["key"])
        st = check_sample(grid, ifds[0], name)
        rec = {"key": r["key"], "composite_date": r["composite_date"], **{k: v for k, v in st.items()}}
        if st["zero_share"] >= MAX_ZERO_SHARE:
            dropped.append(rec)
            print("DROP %s zero_share=%.4f >= %.2f" % (name, st["zero_share"], MAX_ZERO_SHARE))
            stats.append({**rec, "kept": False})
            continue
        valid = st["valid_count"]
        if st["distinct"] < MIN_DISTINCT or valid == 0 or st["count_gt255"] / valid < MIN_GT255_SHARE_OF_VALID \
                or st["mode_share"] >= MAX_ZERO_SHARE:
            raise SystemExit("FATAL: %s degenerate: %r" % (name, st))
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, "%s.bin" % r["composite_date"])
        data = grid.tobytes()  # host is little-endian (asserted in ccrs_cog)
        with open(os.path.join(data_root, rel), "wb") as fh:
            fh.write(data)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "int",
            "bit_width": 16,
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(data),
            "value_count": len(grid),
            "sample_shape": [ccrs_cog.HEIGHT, ccrs_cog.WIDTH],
            "source_key": r["key"],
            "source_etag": r["etag"],
            "composite_start_date": r["composite_date"],
            "zero_share": round(st["zero_share"], 6),
            "min": st["min"],
            "max": st["max"],
            "distinct_values": st["distinct"],
            "sha256": st["sha256"],
        })
        stats.append({**rec, "kept": True})
        print("sample %s zero_share=%.4f min=%d max=%d distinct=%d mean=%.3f gt255_of_valid=%.3f"
              % (rel, st["zero_share"], st["min"], st["max"], st["distinct"], st["mean"],
                 st["count_gt255"] / valid))
    if not index_rows:
        raise SystemExit("FATAL: no samples kept")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "build_stats.json"), "w", encoding="utf-8") as fh:
        json.dump({"kept": len(index_rows), "dropped": [d["key"] for d in dropped], "files": stats},
                  fh, indent=1, sort_keys=True)
    total = sum(r["sample_size_bytes"] for r in index_rows)
    print("built samples=%d dropped=%d total_bytes=%d" % (len(index_rows), len(dropped), total))


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    if cmd == "check-rights":
        check_rights(argv[2])
    elif cmd == "check-listing":
        check_listing(argv[2], argv[3])
    elif cmd == "build":
        build(argv[2], argv[3], argv[4])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
