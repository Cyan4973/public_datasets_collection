#!/usr/bin/env python3
"""IMAGE FUV WIC K0 (im_k0_wic) CDF -> raw int16 little-endian WIC_PIXELS frames.

Subcommands:
  etag      check one downloaded file against its pinned S3 ETag
  validate  structural/semantic validation of every pinned CDF (download.sh)
  build     select frames and write samples + index (build.sh)

Selection rule (applied per pinned daily file, in record order):
  a record is eligible when
    - HV_MCP >= 1000 V (MCP high voltage at its operating level; days or
      record runs with the camera high voltage off/ramping are dark bias
      frames, a different regime),
    - DATA_QUAL == 1 (the only value present in every probed file),
    - EPOCH is not fill, lies inside the file's UTC day and is strictly
      greater than the previous eligible record's EPOCH,
    - no WIC_PIXELS value is negative (FILLVAL -32768, or int16-wrapped
      over-range pixels in the brightest dayglow),
    - no image row (256 pixels) is entirely zero (telemetry packet dropouts
      come as 16-row all-zero blocks; this also drops all-zero frames and the
      April-May 2000 commissioning half-frame mode),
    - the frame has at least 256 distinct values (non-degenerate).
  From the eligible records of each day, PER_DAY frames are kept, evenly
  spaced over the eligible list: eligible[floor(j * m / PER_DAY)] for
  j = 0..PER_DAY-1 (all of them if m <= PER_DAY).
"""

import argparse
import datetime as dt
import hashlib
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdf26r import CDF, CDFError  # noqa: E402

DATASET_ID = "spdf_image_fuv_wic_k0_auroral_raw_pixels_i16"
SERIES_ID = "wic_pixels_i16"
PER_DAY = 160
HV_MCP_MIN = 1000.0
NPIX = 256 * 256
FRAME_BYTES = NPIX * 2
CDF_EPOCH_0001 = 366 * 86400000.0  # ms from 0000-01-01 to 0001-01-01
PART = 8 * 1024 * 1024  # S3 multipart part size used by the mirror


def s3_etag(path):
    h_all = hashlib.md5()
    parts = []
    with open(path, "rb") as f:
        while True:
            b = f.read(PART)
            if not b:
                break
            parts.append(hashlib.md5(b).digest())
            h_all.update(b)
    if len(parts) <= 1:
        return h_all.hexdigest(), h_all.hexdigest()
    return hashlib.md5(b"".join(parts)).hexdigest() + "-%d" % len(parts), h_all.hexdigest()


def etag_matches(path, etag):
    multi, single = s3_etag(path)
    return etag == (multi if "-" in etag else single)


def epoch_to_dt(ms):
    return dt.datetime(1, 1, 1) + dt.timedelta(milliseconds=ms - CDF_EPOCH_0001)


def read_sources(path):
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        assert header == ["key", "filename", "size_bytes", "etag", "last_modified"], header
        for line in f:
            if not line.strip():
                continue
            k, fn, size, etag, lm = line.rstrip("\n").split("\t")
            rows.append({"key": k, "filename": fn, "size_bytes": int(size), "etag": etag,
                         "last_modified": lm, "day": fn.split("_")[3]})
    return rows


def open_wic(path):
    """Parse a WIC K0 CDF and check the declared structure; returns (cdf, info)."""
    with open(path, "rb") as f:
        data = f.read()
    c = CDF(data)
    if c.r_dim_sizes != (256, 256) or not c.row_major:
        raise CDFError(f"unexpected rDimSizes {c.r_dim_sizes} row_major={c.row_major}")
    need = ("WIC_PIXELS", "EPOCH", "DATA_QUAL", "HV_MCP", "INSTRUMENT_ID")
    for n in need:
        if n not in c.rvars:
            raise CDFError(f"missing rVariable {n}")
    v = c.rvars["WIC_PIXELS"]
    if v.data_type != 2 or v.num_elems != 1:
        raise CDFError(f"WIC_PIXELS data type {v.data_type}/{v.num_elems}, expected CDF_INT2")
    if not (v.flags & 1) or tuple(x != 0 for x in v.dim_varys) != (True, True):
        raise CDFError("WIC_PIXELS must be record-variant with dim varys T,T")
    if c.record_size(v) != FRAME_BYTES:
        raise CDFError("WIC_PIXELS record size mismatch")
    if c.rattr_value("FILLVAL", "WIC_PIXELS") != -32768:
        raise CDFError("WIC_PIXELS FILLVAL changed")
    if c.rattr_value("UNITS", "WIC_PIXELS") != "digital words":
        raise CDFError("WIC_PIXELS UNITS changed")
    if c.rvars["EPOCH"].data_type != 31:
        raise CDFError("EPOCH is not CDF_EPOCH")
    if c.global_attrs().get("Logical_source") != ["im_k0_wic"]:
        raise CDFError("Logical_source is not im_k0_wic")
    nrec = v.max_rec + 1
    for n in ("EPOCH", "DATA_QUAL", "HV_MCP", "INSTRUMENT_ID"):
        if c.rvars[n].max_rec + 1 != nrec:
            raise CDFError(f"{n} has {c.rvars[n].max_rec + 1} records, WIC_PIXELS {nrec}")
    for n in c.rvars.values():
        c.check_plain(n)
    offs = c.record_offsets("WIC_PIXELS")
    if len(offs) != nrec:
        raise CDFError("record offset count mismatch")
    inst = c.read_values("INSTRUMENT_ID")
    for i in range(nrec):
        if not inst[i * 6:(i + 1) * 6].startswith(b"WIC"):
            raise CDFError(f"INSTRUMENT_ID record {i} is {inst[i*6:(i+1)*6]!r}")
    info = {
        "nrec": nrec,
        "offs": offs,
        "epoch": c.read_values("EPOCH"),
        "qual": c.read_values("DATA_QUAL"),
        "hv_mcp": c.read_values("HV_MCP"),
    }
    return c, info


def classify(c, info, day):
    """Return (eligible_records, reject_counts, per_record_reasons)."""
    d0 = dt.datetime.strptime(day, "%Y%m%d")
    d1 = d0 + dt.timedelta(days=1)
    eligible = []
    reasons = {}
    last_ep = None
    for i in range(info["nrec"]):
        ep = info["epoch"][i]
        r = None
        if info["hv_mcp"][i] < HV_MCP_MIN:
            r = "hv_mcp_below_operating"
        elif info["qual"][i] != 1:
            r = "data_qual_not_1"
        elif ep < 0 or not (d0 <= epoch_to_dt(ep) < d1):
            r = "epoch_fill_or_outside_day"
        elif last_ep is not None and ep <= last_ep:
            r = "epoch_not_increasing"
        else:
            o = info["offs"][i]
            a = struct.unpack_from(">%dh" % NPIX, c.data, o)
            if min(a) < 0:
                r = "negative_or_fill_pixel"
            elif any(not any(a[k:k + 256]) for k in range(0, NPIX, 256)):
                r = "all_zero_row_dropout"
            elif len(set(a)) < 256:
                r = "degenerate_lt_256_distinct"
        if r is None:
            eligible.append(i)
            last_ep = ep
        reasons[i] = r or "eligible"
    counts = {}
    for r in reasons.values():
        counts[r] = counts.get(r, 0) + 1
    return eligible, counts, reasons


def pick(eligible, k=PER_DAY):
    m = len(eligible)
    if m <= k:
        return list(eligible)
    return [eligible[(j * m) // k] for j in range(k)]


def frame_le(c, off):
    a = struct.unpack_from(">%dh" % NPIX, c.data, off)
    return struct.pack("<%dh" % NPIX, *a), a


def cmd_etag(args):
    ok = etag_matches(args.file, args.etag)
    if not ok:
        print(f"ETag mismatch for {args.file}: expected {args.etag}, got {s3_etag(args.file)[0]}", file=sys.stderr)
        return 1
    return 0


def cmd_validate(args):
    root = os.path.join(args.repo_root, args.data_dir)
    src_dir = os.path.join(root, "downloads", DATASET_ID, "cdf")
    total_elig = 0
    for s in read_sources(args.sources):
        p = os.path.join(src_dir, s["filename"])
        c, info = open_wic(p)
        elig, counts, _ = classify(c, info, s["day"])
        total_elig += min(len(elig), PER_DAY)
        print(f"validate {s['filename']} records={info['nrec']} eligible={len(elig)} {json.dumps(counts, sort_keys=True)}")
        if len(elig) < PER_DAY // 2:
            print(f"too few eligible frames in {s['filename']}", file=sys.stderr)
            return 1
    print(f"validate ok expected_samples={total_elig}")
    return 0


def cmd_build(args):
    root = os.path.join(args.repo_root, args.data_dir)
    src_dir = os.path.join(root, "downloads", DATASET_ID, "cdf")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".i16"):
            os.remove(os.path.join(out_dir, f))
    rows = []
    sel_lines = ["filename\tsha256\trecords\teligible\tkept\treject_counts"]
    seen = set()
    for s in read_sources(args.sources):
        p = os.path.join(src_dir, s["filename"])
        with open(p, "rb") as f:
            sha = hashlib.sha256(f.read()).hexdigest()
        c, info = open_wic(p)
        elig, counts, _ = classify(c, info, s["day"])
        kept = pick(elig)
        for i in kept:
            raw, a = frame_le(c, info["offs"][i])
            h = hashlib.sha256(raw).hexdigest()
            if h in seen:
                raise SystemExit(f"duplicate frame content {s['filename']} record {i}")
            seen.add(h)
            name = f"im_k0_wic_{s['day']}_r{i:04d}.i16"
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            with open(os.path.join(root, rel), "wb") as f:
                f.write(raw)
            ep = info["epoch"][i]
            rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "int",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": FRAME_BYTES,
                "value_count": NPIX,
                "shape": [256, 256],
                "source_key": s["key"],
                "source_record": i,
                "epoch_cdf_ms": ep,
                "epoch_utc": epoch_to_dt(ep).isoformat(timespec="milliseconds"),
                "hv_mcp_v": round(info["hv_mcp"][i], 3),
                "min": min(a),
                "max": max(a),
                "sha256": h,
            })
        sel_lines.append("\t".join([s["filename"], sha, str(info["nrec"]), str(len(elig)),
                                    str(len(kept)), json.dumps(counts, sort_keys=True)]))
        print(f"build {s['filename']} records={info['nrec']} eligible={len(elig)} kept={len(kept)} {json.dumps(counts, sort_keys=True)}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "selection.tsv"), "w") as f:
        f.write("\n".join(sel_lines) + "\n")
    print(f"build samples={len(rows)} bytes={len(rows) * FRAME_BYTES}")
    return 0


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    e = sub.add_parser("etag")
    e.add_argument("file")
    e.add_argument("etag")
    for name in ("validate", "build"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", required=True)
    args = ap.parse_args()
    return {"etag": cmd_etag, "validate": cmd_validate, "build": cmd_build}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
