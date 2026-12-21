#!/usr/bin/env python3
"""Offline half of discover.sh: turn the cached DANDI:002181 probes into
selection.tsv and excluded.tsv. All network I/O is done by discover.sh (curl).

Subcommands (all take --cache DIR):
  list-gapfree   print "asset_id<TAB>blob_url" for every gap-free .abf asset
  list-notes     print "local_name<TAB>blob_url" for every rawdata_readingnotes.json
  list-windows   print "name<TAB>start<TAB>end<TAB>blob_url" for 5 probe windows
                 of every header-passing file (needs hdr/<asset_id>.bin)
  list-assets    print "asset_id" for every selected asset (needs selection.tsv)
  select         write selection.tsv and excluded.tsv into --recipe-dir
"""
import argparse
import collections
import json
import os
import statistics
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import abf2  # noqa: E402

S3 = "https://dandiarchive.s3.amazonaws.com/blobs/%s/%s/%s"
EXPECTED_ADC = [("Vm_1_prim", "mV"), ("Im_1_sec", "pA")], [("Vm_2_prim", "mV"), ("Im_2_sec", "pA")]
EXPECTED_PROTOCOLS = {
    "dumperModeRecording_ch1_currentClamp.pro": 0,
    "dumperModeRecording_ch2_currentClamp.pro": 1,
}
EXPECTED_GAIN_KEY = (10.0, 32768, 0.01, 1.0, 1.0, 1.0, 0.0, 0.0)
WINDOW_FRACTIONS = (0.05, 0.25, 0.50, 0.75, 0.95)
WINDOW_BYTES = 32768
VM_BAND_MV = (-85.0, -25.0)
RAIL_CODE = 32700
MIN_VM_VALUES = 1_000_000
MAX_VM_VALUES = 30_000_000
TARGET_VM_VALUES = 5_000_000


def blob_url(blob):
    return S3 % (blob[0:3], blob[3:6], blob)


def load_assets(cache):
    out = []
    for p in sorted(os.listdir(cache)):
        if p.startswith("assets_p") and p.endswith(".json"):
            out += json.load(open(os.path.join(cache, p)))["results"]
    return out


def is_gapfree(path):
    return path.endswith(".abf") and os.path.basename(path).startswith("gapFree")


def header_verdict(h):
    """Return None if the header has the recipe's exact configuration, else a reason."""
    if h["n_adc"] == 4:
        return "config_dual_cell_4adc"
    if h["operation_mode"] != 3:
        return "config_mode%d" % h["operation_mode"]
    if h["data_format"] != 0:
        return "config_not_int16"
    if abs(h["adc_interval_us"] - 50.0) > 1e-6:
        return "config_interval"
    if h["n_adc"] != 2:
        return "config_nadc%d" % h["n_adc"]
    proto = h["protocol_path"].replace("\\", "/").split("/")[-1]
    if proto not in EXPECTED_PROTOCOLS:
        return "config_protocol"
    names = [(a["name"], a["units"]) for a in h["adcs"]]
    if names != EXPECTED_ADC[EXPECTED_PROTOCOLS[proto]]:
        return "config_adc_names"
    if abs(h["adcs"][1]["instrument_scale"] - 0.0005) > 1e-9:
        return "config_im_scale"
    if abf2.gain_key(h) != EXPECTED_GAIN_KEY:
        return "config_gain_chain"
    if h["adcs"][0]["telegraph_filter"] != 10000.0:
        return "config_filter"
    if h["data_count"] % 2 != 0 or h["data_elem_bytes"] != 2:
        return "config_data_layout"
    return None


def headers(cache, assets):
    out = {}
    for a in assets:
        if not is_gapfree(a["path"]):
            continue
        with open(os.path.join(cache, "hdr", a["asset_id"] + ".bin"), "rb") as f:
            out[a["asset_id"]] = abf2.parse_header(f.read())
    return out


def window_ranges(h):
    nb = h["data_count"] * 2
    for i, frac in enumerate(WINDOW_FRACTIONS):
        st = h["data_offset"] + (int(nb * frac) // 4) * 4
        en = min(st + WINDOW_BYTES, h["data_offset"] + nb) - 1
        yield i, st, en


def notes_blocks(cache):
    excl = set()
    d = os.path.join(cache, "notes")
    for name in sorted(os.listdir(d)):
        parts = name.split("__")
        sess = "/".join(parts[:2])
        js = json.load(open(os.path.join(d, name)))
        for blk in js.get("nonrecordingblocks") or []:
            excl.add(sess + "/" + blk)
    return excl


def probe_stats(cache, aid):
    meds, allv = [], []
    for i in range(len(WINDOW_FRACTIONS)):
        b = open(os.path.join(cache, "win", "%s_%d.bin" % (aid, i)), "rb").read()
        v = struct.unpack("<%dh" % (len(b) // 2), b)[0::2]
        allv += v
        meds.append(statistics.median(v))
    mvpc = 10.0 / 32768 / 0.01
    return [m * mvpc for m in meds], sum(1 for x in allv if abs(x) >= RAIL_CODE)


def cmd_select(args):
    cache = args.cache
    assets = load_assets(cache)
    by_id = {a["asset_id"]: a for a in assets}
    hdrs = headers(cache, assets)
    excl_notes = notes_blocks(cache)
    reasons = collections.Counter()
    excluded = []
    passing = []
    for aid, h in sorted(hdrs.items(), key=lambda kv: by_id[kv[0]]["path"]):
        a = by_id[aid]
        path = a["path"]
        r = header_verdict(h)
        meds = None
        if r is None and path in excl_notes:
            r = "readingnotes_nonrecordingblock"
        if r is None:
            meds, rail = probe_stats(cache, aid)
            inband = sum(1 for m in meds if VM_BAND_MV[0] <= m <= VM_BAND_MV[1])
            if rail:
                r = "probe_railed"
            elif inband < 4:
                r = "probe_vm_out_of_band"
            elif h["data_count"] // 2 < MIN_VM_VALUES:
                r = "short_lt_1M_vm"
        if r is None:
            passing.append((a, h, meds))
        else:
            excluded.append((a, r))
            reasons[r] += 1
    bysub = collections.defaultdict(list)
    for a, h, meds in passing:
        bysub[a["path"].split("/")[0]].append((a, h, meds))
    selected = []
    for sub, lst in sorted(bysub.items()):
        cand = [x for x in lst if x[1]["data_count"] // 2 <= MAX_VM_VALUES]
        for x in lst:
            if x[1]["data_count"] // 2 > MAX_VM_VALUES:
                excluded.append((x[0], "size_outlier_gt_30M_vm"))
                reasons["size_outlier_gt_30M_vm"] += 1
        if not cand:
            continue
        best = min(cand, key=lambda x: (abs(x[1]["data_count"] // 2 - TARGET_VM_VALUES), x[0]["path"]))
        selected.append(best)
        for x in cand:
            if x is not best:
                excluded.append((x[0], "not_chosen_one_per_subject"))
                reasons["not_chosen_one_per_subject"] += 1

    meta = {}
    for a, _, _ in selected:
        p = os.path.join(cache, "asset_%s.json" % a["asset_id"])
        if os.path.exists(p):
            meta[a["asset_id"]] = json.load(open(p))
    if args.require_asset_meta:
        missing = [a["asset_id"] for a, _, _ in selected if a["asset_id"] not in meta]
        if missing:
            sys.exit("missing asset metadata for %d selected assets; run list-assets fetch" % len(missing))
    cols = ["subject", "session", "path", "asset_id", "blob_id", "size_bytes", "sha256",
            "data_offset", "data_count", "vm_count", "vm_channel", "protocol", "probe_median_mv"]
    with open(os.path.join(args.recipe_dir, "selection.tsv"), "w") as f:
        f.write("\t".join(cols) + "\n")
        for a, h, meds in selected:
            m = meta.get(a["asset_id"], {})
            sha = m.get("digest", {}).get("dandi:sha2-256", "")
            if m and (m.get("contentSize") != a["size"] or m.get("path") != a["path"]):
                sys.exit("asset metadata disagrees with listing for %s" % a["path"])
            parts = a["path"].split("/")
            f.write("\t".join(str(x) for x in [
                parts[0], parts[1], a["path"], a["asset_id"], a["blob"], a["size"], sha,
                h["data_offset"], h["data_count"], h["data_count"] // 2, h["adcs"][0]["name"],
                h["protocol_path"].replace("\\", "/").split("/")[-1],
                ",".join("%.1f" % x for x in meds)]) + "\n")
    with open(os.path.join(args.recipe_dir, "excluded.tsv"), "w") as f:
        f.write("path\tasset_id\tsize_bytes\treason\n")
        for a, r in sorted(excluded, key=lambda x: x[0]["path"]):
            f.write("%s\t%s\t%d\t%s\n" % (a["path"], a["asset_id"], a["size"], r))
    vm = sum(h["data_count"] // 2 for _, h, _ in selected)
    print("gapfree_files=%d selected=%d subjects=%d vm_values=%d primary_bytes=%d download_bytes=%d"
          % (len(hdrs), len(selected), len({a["path"].split("/")[0] for a, _, _ in selected}),
             vm, 2 * vm, sum(a["size"] for a, _, _ in selected)))
    print("excluded_by_reason " + " ".join("%s=%d" % kv for kv in sorted(reasons.items())))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd")
    ap.add_argument("--cache", required=True)
    ap.add_argument("--recipe-dir", default=os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    ap.add_argument("--require-asset-meta", action="store_true")
    args = ap.parse_args()
    if args.cmd == "list-gapfree":
        for a in load_assets(args.cache):
            if is_gapfree(a["path"]):
                print("%s\t%s" % (a["asset_id"], blob_url(a["blob"])))
    elif args.cmd == "list-notes":
        for a in load_assets(args.cache):
            if a["path"].endswith("_rawdata_readingnotes.json"):
                print("%s\t%s" % (a["path"].replace("/", "__"), blob_url(a["blob"])))
    elif args.cmd == "list-windows":
        assets = load_assets(args.cache)
        by_id = {a["asset_id"]: a for a in assets}
        for aid, h in headers(args.cache, assets).items():
            if header_verdict(h) is None:
                for i, st, en in window_ranges(h):
                    print("%s_%d\t%d\t%d\t%s" % (aid, i, st, en, blob_url(by_id[aid]["blob"])))
    elif args.cmd == "list-assets":
        with open(os.path.join(args.recipe_dir, "selection.tsv")) as f:
            next(f)
            for line in f:
                print(line.split("\t")[3])
    elif args.cmd == "select":
        cmd_select(args)
    else:
        sys.exit("unknown command " + args.cmd)


if __name__ == "__main__":
    main()
