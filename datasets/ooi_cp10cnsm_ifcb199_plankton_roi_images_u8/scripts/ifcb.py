#!/usr/bin/env python3
"""IFCB199 (OOI CP10CNSM moored) helpers: bin selection, header/ADC checks, ROI build.

Pure standard library. Network I/O is done by the shell scripts with curl;
this module only parses files that curl already fetched.

Subcommands:
  candidates   ordered IFCB199 candidate bins from a list_bins JSON
  targets      evenly spaced target index windows
  check-meta   validate one bin's API JSON + .hdr + HEAD sizes (discovery)
  check-bin    full semantic check of one downloaded bin (download/build)
  build        emit one uint8 sample per ROI plus samples.jsonl
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import statistics
import sys
from pathlib import Path

DATASET_ID = "ooi_cp10cnsm_ifcb199_plankton_roi_images_u8"
SERIES_ID = "ifcb199_roi_pixels_u8"
INSTRUMENT = "IFCB199"
DATASET = "PioneerMABMoored"
SITE_TAG = "site_cp10cnsm"
DEPTH_M = 7.0
N_TARGET_BINS = 36
EXPECTED_TAGS = {"site_cp10cnsm", "targetdepth_7m"}
# The moored deployment degrades in its last week (from 2025-03-30: many more
# ROIs than triggers, 15-390 kB mean ROI, qc_* tags, recovery on 2025-04-05).
# Selection stops before that.
WINDOW_START = "2024-04-03T00:00:00Z"
WINDOW_END_EXCLUSIVE = "2025-03-29T00:00:00Z"
MAX_ROI_PER_TRIGGER = 1.05
MAX_MEAN_ROI_BYTES = 20000

# Camera / blob-detector / acquisition settings that must be identical in
# every selected bin's .hdr (they set ROI geometry and pixel intensity scale).
REQUIRED_HDR = {
    "imagerID": "199",
    "sampleType": "Normal",
    "cameraGain": "6",
    "binarizeThreshold": "8",
    "minimumBlobArea": "2000",
    "blobXgrowAmount": "20",
    "blobYgrowAmount": "5",
    "minimumGapBewtweenAdjacentBlobs": "50",
    "FlashlampControlVoltage": "3.4",
    "intervalBetweenAlternateHardwareSettings": "0",
    "hasCamera": "True",
    "runningCamera": "True",
    "flash": "True",
    "FileComment": "CP10CNSM-00001 deployment",
}
ADC_FORMAT = (
    "trigger#, ADCtime, PMTA, PMTB, PMTC, PMTD, PeakA, PeakB, PeakC, PeakD, TimeOfFlight, "
    "GrabTimeStart, GrabTimeEnd, RoiX, RoiY, RoiWidth, RoiHeight, StartByte, ComparatorOut, "
    "StartPoint, SignalLength, Status, RunTime, InhibitTime"
)


class CheckError(Exception):
    pass


def parse_hdr(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    text = path.read_bytes().decode("ascii", errors="strict")
    for line in text.splitlines():
        if ": " in line:
            key, value = line.split(": ", 1)
            out[key.strip()] = value.strip()
    return out


def check_hdr(hdr: dict[str, str]) -> None:
    for key, want in REQUIRED_HDR.items():
        got = hdr.get(key)
        if got != want:
            raise CheckError(f"hdr {key}={got!r} expected {want!r}")
    if hdr.get("ADCFileFormat") != ADC_FORMAT:
        raise CheckError(f"hdr ADCFileFormat differs: {hdr.get('ADCFileFormat')!r}")
    for key in ("roiCount", "triggerCount"):
        if not hdr.get(key, "").isdigit():
            raise CheckError(f"hdr {key} not an integer: {hdr.get(key)!r}")


def check_regime(num_images: int, num_triggers: int, roi_len: int) -> None:
    """Reject bins outside the normal moored imaging regime (fouling / on-deck)."""
    if num_images > MAX_ROI_PER_TRIGGER * num_triggers:
        raise CheckError(f"{num_images} ROIs > {MAX_ROI_PER_TRIGGER} x {num_triggers} triggers")
    if roi_len > MAX_MEAN_ROI_BYTES * num_images:
        raise CheckError(f"mean ROI {roi_len / num_images:.0f} px > {MAX_MEAN_ROI_BYTES}")
    if roi_len < 2000 * num_images:
        raise CheckError("roi file too small for minimumBlobArea")


def adc_columns(hdr: dict[str, str]) -> tuple[int, int, int, int]:
    names = [n.strip() for n in hdr["ADCFileFormat"].split(",")]
    return len(names), names.index("RoiWidth"), names.index("RoiHeight"), names.index("StartByte")


def parse_adc(adc_path: Path, hdr: dict[str, str], roi_len: int) -> list[tuple[int, int, int, int]]:
    """Return [(adc_row_1based, width, height, start_byte)] for every ROI (width > 0).

    Asserts bounds, contiguity, non-overlap and full coverage of the .roi file.
    """
    ncol, iw, ih, isb = adc_columns(hdr)
    rois: list[tuple[int, int, int, int]] = []
    pos = 0
    with adc_path.open("r", newline="", encoding="ascii") as fh:
        for rownum, row in enumerate(csv.reader(fh), 1):
            if len(row) != ncol:
                raise CheckError(f"adc row {rownum}: {len(row)} columns, expected {ncol}")
            try:
                w = int(row[iw])
                h = int(row[ih])
                sb = int(row[isb])
            except ValueError as exc:
                raise CheckError(f"adc row {rownum}: non-integer ROI geometry ({exc})") from None
            if w == 0:
                if h != 0:
                    raise CheckError(f"adc row {rownum}: width 0 but height {h}")
                continue
            if w < 0 or h <= 0 or sb < 0:
                raise CheckError(f"adc row {rownum}: bad geometry w={w} h={h} start={sb}")
            if sb != pos:
                raise CheckError(f"adc row {rownum}: StartByte {sb} != previous ROI end {pos} (gap/overlap)")
            end = sb + w * h
            if end > roi_len:
                raise CheckError(f"adc row {rownum}: ROI end {end} beyond .roi length {roi_len}")
            rois.append((rownum, w, h, sb))
            pos = end
    if pos != roi_len:
        raise CheckError(f"ROIs cover {pos} bytes but .roi has {roi_len}")
    if int(hdr["roiCount"]) != len(rois):
        raise CheckError(f"hdr roiCount {hdr['roiCount']} != {len(rois)} ADC ROIs")
    if not rois:
        raise CheckError("bin has no ROIs")
    return rois


def cmd_candidates(args: argparse.Namespace) -> int:
    data = json.loads(Path(args.list_json).read_text(encoding="utf-8"))["data"]
    rows = [r for r in data if r["pid"].endswith("_" + INSTRUMENT) and not r.get("skip")
            and WINDOW_START <= r["sample_time"] < WINDOW_END_EXCLUSIVE]
    rows.sort(key=lambda r: (r["sample_time"], r["pid"]))
    if len(rows) < 1000:
        print(f"too few candidates: {len(rows)}", file=sys.stderr)
        return 1
    for r in rows:
        print(f"{r['pid']}\t{r['sample_time']}")
    return 0


def cmd_targets(args: argparse.Namespace) -> int:
    n, k = args.n, args.k
    starts = [round(i * (n - 1) / (k - 1)) for i in range(k)]
    for i, s in enumerate(starts):
        end = starts[i + 1] if i + 1 < k else n
        print(f"{s}\t{end}")
    return 0


def cmd_check_meta(args: argparse.Namespace) -> int:
    try:
        meta = json.loads(Path(args.bin_json).read_text(encoding="utf-8"))
        hdr = parse_hdr(Path(args.hdr))
        hdr_len = Path(args.hdr).stat().st_size
        checks = [
            (meta.get("instrument") == INSTRUMENT, f"instrument {meta.get('instrument')}"),
            (meta.get("primary_dataset") == DATASET, f"primary_dataset {meta.get('primary_dataset')}"),
            (meta.get("sample_type") == "moored", f"sample_type {meta.get('sample_type')}"),
            (float(meta.get("depth", -1)) == DEPTH_M, f"depth {meta.get('depth')}"),
            (set(meta.get("tags", [])) == EXPECTED_TAGS, f"tags {meta.get('tags')}"),
            (not meta.get("skip"), "skip flag set"),
            (int(meta.get("num_images", 0)) > 0, "no images"),
            (int(meta.get("size", -1)) == hdr_len + args.adc_len + args.roi_len,
             f"size {meta.get('size')} != hdr+adc+roi {hdr_len + args.adc_len + args.roi_len}"),
            (int(hdr.get("roiCount", -1)) == int(meta.get("num_images", -2)),
             f"hdr roiCount {hdr.get('roiCount')} != num_images {meta.get('num_images')}"),
        ]
        for ok, why in checks:
            if not ok:
                raise CheckError(why)
        check_hdr(hdr)
        check_regime(int(meta["num_images"]), int(meta["num_triggers"]), args.roi_len)
    except (CheckError, KeyError, ValueError) as exc:
        print(f"REJECT {args.pid}: {exc}", file=sys.stderr)
        return 1
    print("\t".join(str(x) for x in (
        args.pid, meta["timestamp_iso"], meta["num_images"], meta["num_triggers"],
        hdr_len, args.adc_len, args.roi_len, meta["size"],
        hdr.get("PMTAtriggerThreshold_DAQ_MCConly", ""), hdr.get("PMTBtriggerThreshold_DAQ_MCConly", ""),
    )))
    return 0


def load_sources(recipe_dir: Path) -> list[dict[str, str]]:
    with (recipe_dir / "sources.tsv").open(newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def check_bin(download_dir: Path, src: dict[str, str]) -> list[tuple[int, int, int, int]]:
    pid = src["pid"]
    hdr_p, adc_p, roi_p, js_p = (download_dir / f"{pid}.{e}" for e in ("hdr", "adc", "roi", "json"))
    for p, want in ((hdr_p, src["hdr_bytes"]), (adc_p, src["adc_bytes"]), (roi_p, src["roi_bytes"])):
        if not p.is_file():
            raise CheckError(f"missing {p.name}")
        if p.stat().st_size != int(want):
            raise CheckError(f"{p.name} size {p.stat().st_size} != pinned {want}")
    meta = json.loads(js_p.read_text(encoding="utf-8"))
    if meta.get("instrument") != INSTRUMENT or meta.get("primary_dataset") != DATASET \
            or meta.get("sample_type") != "moored" or set(meta.get("tags", [])) != EXPECTED_TAGS \
            or float(meta.get("depth", -1)) != DEPTH_M or int(meta.get("size", -1)) != int(src["bin_size"]):
        raise CheckError(f"bin API metadata no longer matches pinned moored CP10CNSM bin: {pid}")
    hdr = parse_hdr(hdr_p)
    check_hdr(hdr)
    rois = parse_adc(adc_p, hdr, roi_p.stat().st_size)
    if len(rois) != int(src["num_images"]):
        raise CheckError(f"{len(rois)} ROIs != pinned num_images {src['num_images']}")
    if int(hdr["triggerCount"]) != int(src["num_triggers"]):
        raise CheckError(f"hdr triggerCount {hdr['triggerCount']} != pinned {src['num_triggers']}")
    check_regime(len(rois), int(hdr["triggerCount"]), roi_p.stat().st_size)
    return rois


def cmd_check_bin(args: argparse.Namespace) -> int:
    recipe_dir = Path(args.recipe_dir)
    src = {s["pid"]: s for s in load_sources(recipe_dir)}[args.pid]
    try:
        rois = check_bin(Path(args.download_dir), src)
    except (CheckError, ValueError, KeyError, UnicodeDecodeError) as exc:
        print(f"check-bin FAIL {args.pid}: {exc}", file=sys.stderr)
        return 1
    sizes = sorted(w * h for _, w, h, _ in rois)
    print(f"check-bin ok {args.pid} rois={len(rois)} median_px={statistics.median(sizes)} min_px={sizes[0]} max_px={sizes[-1]}")
    return 0


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def cmd_build(args: argparse.Namespace) -> int:
    data_root = Path(args.data_root)
    recipe_dir = Path(args.recipe_dir)
    download_dir = data_root / "downloads" / DATASET_ID
    sample_root = data_root / "samples" / DATASET_ID / SERIES_ID
    index_dir = data_root / "index" / DATASET_ID
    filtered_dir = data_root / "filtered" / DATASET_ID
    sources = load_sources(recipe_dir)
    if len(sources) != N_TARGET_BINS:
        raise SystemExit(f"sources.tsv has {len(sources)} bins, expected {N_TARGET_BINS}")

    plan = {}
    with (download_dir / "download_plan.tsv").open(newline="", encoding="utf-8") as fh:
        for row in csv.DictReader(fh, delimiter="\t"):
            plan[row["filename"]] = row["sha256"]

    index_dir.mkdir(parents=True, exist_ok=True)
    filtered_dir.mkdir(parents=True, exist_ok=True)
    index_tmp = index_dir / "samples.jsonl.part"
    n_samples = n_bytes = 0
    all_sizes: list[int] = []
    per_bin = []
    hist = [0] * 256
    with index_tmp.open("w", encoding="utf-8") as idx:
        for src in sources:
            pid = src["pid"]
            for ext in ("hdr", "adc", "roi"):
                name = f"{pid}.{ext}"
                if sha256_file(download_dir / name) != plan.get(name):
                    raise SystemExit(f"sha256 of {name} differs from download_plan.tsv")
            rois = check_bin(download_dir, src)
            roi_bytes = (download_dir / f"{pid}.roi").read_bytes()
            out_dir = sample_root / pid
            out_dir.mkdir(parents=True, exist_ok=True)
            for rownum, w, h, sb in rois:
                pix = roi_bytes[sb:sb + w * h]
                name = f"{pid}_{rownum:05d}.bin"
                (out_dir / name).write_bytes(pix)
                lo, hi = min(pix), max(pix)
                for v, c in enumerate(_byte_counts(pix)):
                    hist[v] += c
                rel = f"samples/{DATASET_ID}/{SERIES_ID}/{pid}/{name}"
                idx.write(json.dumps({
                    "dataset_id": DATASET_ID,
                    "series_id": SERIES_ID,
                    "sample_path": rel,
                    "numeric_kind": "uint",
                    "bit_width": 8,
                    "endianness": "little",
                    "element_size_bytes": 1,
                    "sample_size_bytes": len(pix),
                    "value_count": len(pix),
                    "shape": [h, w],
                    "axes": ["roi_row", "roi_col"],
                    "bin_pid": pid,
                    "adc_row": rownum,
                    "roi_width": w,
                    "roi_height": h,
                    "sample_time": src["timestamp_iso"],
                    "min": lo,
                    "max": hi,
                }, separators=(",", ":")) + "\n")
                n_samples += 1
                n_bytes += len(pix)
                all_sizes.append(len(pix))
            sizes = sorted(w * h for _, w, h, _ in rois)
            per_bin.append({"pid": pid, "rois": len(rois), "bytes": sum(sizes), "median_px": statistics.median(sizes)})
            print(f"bin {pid} rois={len(rois)} bytes={sum(sizes)}", flush=True)
    os.replace(index_tmp, index_dir / "samples.jsonl")
    all_sizes.sort()
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "bins": len(sources),
        "samples": n_samples,
        "bytes": n_bytes,
        "median_sample_values": statistics.median(all_sizes),
        "min_sample_values": all_sizes[0],
        "max_sample_values": all_sizes[-1],
        "distinct_pixel_values": sum(1 for c in hist if c),
        "pixel_mode": max(range(256), key=lambda v: hist[v]),
        "pixel_mode_share": max(hist) / n_bytes,
        "per_bin": per_bin,
    }
    (filtered_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "per_bin"}))
    return 0


def _byte_counts(buf: bytes) -> list[int]:
    counts = [0] * 256
    for v in set(buf):
        counts[v] = buf.count(bytes((v,)))
    return counts


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("candidates"); p.add_argument("list_json"); p.set_defaults(fn=cmd_candidates)
    p = sub.add_parser("targets"); p.add_argument("--n", type=int, required=True)
    p.add_argument("--k", type=int, default=N_TARGET_BINS); p.set_defaults(fn=cmd_targets)
    p = sub.add_parser("check-meta")
    for a in ("--pid", "--bin-json", "--hdr"):
        p.add_argument(a, required=True)
    p.add_argument("--adc-len", type=int, required=True); p.add_argument("--roi-len", type=int, required=True)
    p.set_defaults(fn=cmd_check_meta)
    p = sub.add_parser("check-bin")
    for a in ("--pid", "--download-dir", "--recipe-dir"):
        p.add_argument(a, required=True)
    p.set_defaults(fn=cmd_check_bin)
    p = sub.add_parser("build")
    p.add_argument("--data-root", required=True); p.add_argument("--recipe-dir", required=True)
    p.set_defaults(fn=cmd_build)
    args = ap.parse_args()
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
