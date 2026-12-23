#!/usr/bin/env python3
"""Independent verification for darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8.

Does not import lrs_label.py / lrs_ss.py: the label is re-read with its own
block-slicing regex parser, the regime constants are restated here, the IMAGE
object is re-sliced from every pinned download, the keep rule is re-derived,
and every sample is byte-compared. Also checks SHA256SUMS, index rows, manifest
totals, floors, and global degeneracy.
"""
import argparse
import hashlib
import json
import os
import re
import sys
import tomllib

DATASET_ID = "darts_selene_lrs_sndr_ss_high_radargram_echo_dn_u8"
SERIES_ID = "lrs_ss_high_echo_dn_u8"
N_PULSES = 12000
HDR_ENTRY = 41
IMG_REC = 42
PMIN_LO, PMIN_HI = -206.0, -199.0
PMAX_LO, PMAX_HI = -80.0, -70.0
DOMINANT = 0.80
MIN_DISTINCT = 32
REQ_INDEX = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
             "endianness", "element_size_bytes", "sample_size_bytes", "value_count"}


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def kv(block, key):
    m = re.search(r"(?m)^\s*" + re.escape(key) + r"\s*=\s*(\S[^\r\n]*?)\s*$", block)
    if not m:
        fail(f"label key {key} missing")
    return m.group(1)


def read_label(text):
    i = text.find("OBJECT = CONTAINER")
    j = text.find("OBJECT = IMAGE")
    if i < 0 or j < 0 or j < i:
        fail("label lacks CONTAINER/IMAGE blocks in order")
    top = text[:i]
    cont = text[i:text.find("END_OBJECT = CONTAINER")]
    img = text[j:text.find("END_OBJECT = IMAGE")]
    # CONTAINER block: its own BYTES/REPETITIONS precede the first nested COLUMN
    cont_head = cont[:cont.find("OBJECT = COLUMN")]
    ptr = re.search(r'\^IMAGE\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*\)', top)
    if not ptr:
        fail("no ^IMAGE pointer")
    pm = re.search(r"Pmax\s*=\s*(-?[\d.]+)\s*,\s*Pmin\s*=\s*(-?[\d.]+)", img)
    if not pm:
        fail("no Pmax/Pmin note")
    return {
        "product_id": kv(top, "PRODUCT_ID").strip('"'),
        "mode": kv(top, "INSTRUMENT_MODE_ID").strip('"'),
        "record_bytes": int(kv(top, "RECORD_BYTES")),
        "file_records": int(kv(top, "FILE_RECORDS")),
        "img_file": ptr.group(1), "img_rec": int(ptr.group(2)),
        "hdr_bytes": int(kv(cont_head, "BYTES")),
        "reps": int(kv(cont_head, "REPETITIONS")),
        "lines": int(kv(img, "LINES")),
        "ns": int(kv(img, "LINE_SAMPLES")),
        "bits": int(kv(img, "SAMPLE_BITS")),
        "stype": kv(img, "SAMPLE_TYPE"),
        "bands": int(kv(img, "BANDS")),
        "pmax": float(pm.group(1)), "pmin": float(pm.group(2)),
    }


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    data = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(os.path.abspath(a.repo_root), a.data_dir)
    dl = os.path.join(data, "downloads", DATASET_ID)

    with open(a.sources) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        src = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh]
    if len(src) != 31:
        fail(f"{len(src)} sources")

    sums = {}
    for line in open(os.path.join(dl, "SHA256SUMS")):
        h, name = line.split()
        sums[name] = h
    if set(sums) != {f"{r['product_id']}.{e}" for r in src for e in ("lbl", "img")}:
        fail("SHA256SUMS names != pinned products")

    index = [json.loads(l) for l in open(os.path.join(data, "index", DATASET_ID, "samples.jsonl"))]
    by_pid = {}
    for r in index:
        missing = REQ_INDEX - set(r)
        if missing:
            fail(f"index row lacks {missing}")
        by_pid[r["product_id"]] = r

    expected_keep = []
    glob_hist = [0] * 256
    for s in src:
        pid = s["product_id"]
        lraw = open(os.path.join(dl, pid + ".lbl"), "rb").read()
        if sha256(lraw) != s["lbl_sha256"] or sha256(lraw) != sums[pid + ".lbl"]:
            fail(f"{pid}.lbl checksum")
        L = read_label(lraw.decode("latin-1"))
        if L["product_id"] != pid or L["img_file"] != pid + ".img":
            fail(f"{pid}: product id / image file name")
        if not (L["ns"] == L["record_bytes"] == L["reps"] == N_PULSES):
            fail(f"{pid}: LINE_SAMPLES/RECORD_BYTES/REPETITIONS != 12000")
        if L["hdr_bytes"] != HDR_ENTRY or L["img_rec"] != IMG_REC or L["file_records"] != 41 + L["lines"]:
            fail(f"{pid}: header layout")
        if (L["bits"], L["stype"], L["bands"], L["mode"]) != (8, "LSB_UNSIGNED_INTEGER", 1, "SDR-W"):
            fail(f"{pid}: pixel type / mode")
        if not (PMIN_LO <= L["pmin"] <= PMIN_HI and PMAX_LO <= L["pmax"] <= PMAX_HI):
            fail(f"{pid}: Pmin/Pmax outside window")
        if L["lines"] != int(s["lines"]) or abs(L["pmin"] - float(s["pmin"])) > 1e-9:
            fail(f"{pid}: label disagrees with sources.tsv")
        raw = open(os.path.join(dl, pid + ".img"), "rb").read()
        if len(raw) != int(s["img_size"]) or len(raw) != L["file_records"] * L["record_bytes"]:
            fail(f"{pid}.img size")
        if sha256(raw) != sums[pid + ".img"]:
            fail(f"{pid}.img checksum")
        off = (L["img_rec"] - 1) * L["record_bytes"]
        img = raw[off:]
        if len(img) != L["lines"] * L["ns"]:
            fail(f"{pid}: image length")
        hist = [img.count(bytes([v])) for v in range(256)]
        n = len(img)
        keep = max(hist) / n < DOMINANT and sum(1 for c in hist if c) >= MIN_DISTINCT
        if keep:
            expected_keep.append(pid)
            r = by_pid.get(pid)
            if r is None:
                fail(f"{pid}: kept by rule but not indexed")
            sp = os.path.join(data, r["sample_path"])
            sb = open(sp, "rb").read()
            if sb != img:
                fail(f"{pid}: sample bytes differ from re-sliced IMAGE object")
            if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                    r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 8, "little", 1):
                fail(f"{pid}: index type fields")
            if r["sample_size_bytes"] != n or r["value_count"] != n or os.path.getsize(sp) != n:
                fail(f"{pid}: index sizes")
            if r["sample_shape"] != [L["lines"], L["ns"]] or r["sha256"] != sha256(img):
                fail(f"{pid}: index shape/sha256")
            if r["pmin_dbw_m2"] != L["pmin"] or r["pmax_dbw_m2"] != L["pmax"]:
                fail(f"{pid}: index Pmin/Pmax")
            if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
                fail(f"{pid}: sample path")
            for v in range(256):
                glob_hist[v] += hist[v]
    if sorted(by_pid) != sorted(expected_keep):
        fail(f"indexed products {len(by_pid)} != rule-kept {len(expected_keep)}")
    sdir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    if sorted(os.listdir(sdir)) != sorted(p + ".u8" for p in expected_keep):
        fail("sample directory contents != kept products")

    total = sum(glob_hist)
    sizes = sorted(r["value_count"] for r in index)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total < 10000 or median < 1000:
        fail("below floor")
    if total > 1_000_000_000:
        fail("over 1 GB cap")
    if sum(1 for c in glob_hist if c) < 64 or max(glob_hist) / total >= 0.80:
        fail("global series degenerate")

    man = tomllib.load(open(a.manifest, "rb"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series")
    if ser[0]["sample_count"] != len(index) or ser[0]["total_size_bytes"] != total:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != "
             f"realized {len(index)}/{total}")
    res = {r["id"]: r for r in man["resources"]}
    if res["lrs_ss_high_img"]["size_bytes"] != sum(int(s["img_size"]) for s in src):
        fail("manifest img resource size")
    if res["lrs_ss_high_lbl"]["size_bytes"] != sum(int(s["lbl_size"]) for s in src):
        fail("manifest lbl resource size")
    modal = max(range(256), key=lambda v: glob_hist[v])
    print(f"verify ok: {len(index)} samples, {total} values, median {median}, "
          f"distinct {sum(1 for c in glob_hist if c)}, modal DN {modal} share {glob_hist[modal] / total:.4f}, "
          f"DN255 share {glob_hist[255] / total:.4f}")


if __name__ == "__main__":
    main()
