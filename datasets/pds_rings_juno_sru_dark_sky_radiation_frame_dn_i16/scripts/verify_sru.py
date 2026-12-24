#!/usr/bin/env python3
"""Independent re-derivation and checks for the Juno SRU dark-sky radiation frames.

Does not import sru.py.  It re-reads frames.tsv and the downloaded files, then:
  * re-parses each label with its own regexes (scope keys, ^IMAGE offset,
    MD5_CHECKSUM) and checks the label MD5 against frames.tsv and INDEX.TAB;
  * re-parses the FITS header cards with its own code, derives the image offset
    and file size, checks the file MD5, and decodes the pixels with
    struct.unpack('>262144h') / struct.pack('<262144h') (sru.py uses
    array.byteswap);
  * byte-compares every sample, recomputes every index statistic, re-applies
    the withholding policy (negative DN, constant frame, readout border not
    zero, >50% zero pixels) and checks the withheld set;
  * rejects degenerate samples (fewer than 32 distinct values, one value over
    50% of pixels, zero range), stray files, and manifest count/size drift;
  * rejects non-radiation saturation (stray-light bands, bright-source bleed
    columns): the largest 8-connected region of pixels >= SAT_DN must not
    exceed SAT_MAX_REGION pixels (particle hits and tracks stay below ~100).
"""
import argparse
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "pds_rings_juno_sru_dark_sky_radiation_frame_dn_i16"
SERIES_ID = "sru_dark_sky_radiation_frame_dn_i16"
N = 512 * 512
INDEX_MD5 = "61232c5a004262b0646082c7450ffadc"
SCOPE = {
    "TARGET_NAME": "DARK SKY", "RATIONALE_DESC": "Radiation", "JNO:TDI_ON": "NO",
    "SAMPLE_TYPE": "MSB_INTEGER", "SAMPLE_BITS": "16", "LINES": "512", "LINE_SAMPLES": "512",
    "OFFSET": "0", "SCALING_FACTOR": "1.0", "INSTRUMENT_NAME": "STELLAR REFERENCE UNIT",
}

SAT_DN = 10000
SAT_MAX_REGION = 1000


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def label_value(text, key):
    m = re.search(r"^[ \t]*" + re.escape(key) + r"[ \t]*=[ \t]*(.*?)[ \t]*\r?$", text, re.M)
    if not m:
        return None
    return m.group(1).strip().strip('"').strip()


def label_fit_md5(text):
    return label_value(text, "MD5_CHECKSUM")


def fits_cards(blob):
    cards, i = {}, 0
    while True:
        c = blob[i:i + 80]
        if len(c) < 80:
            fail("FITS header without END")
        i += 80
        k = c[:8].decode("latin-1").rstrip()
        if k == "END":
            return cards, -(-i // 2880) * 2880
        if c[8:10] == b"= " and k not in cards:
            cards[k] = c[10:].decode("latin-1").split("/")[0].strip()


def decode_independent(blob):
    cards, off = fits_cards(blob)
    if (cards.get("BITPIX"), cards.get("NAXIS"), cards.get("NAXIS1"), cards.get("NAXIS2")) != ("16", "2", "512", "512"):
        fail(f"FITS geometry {cards}")
    if float(cards.get("BZERO", "0")) != 0.0 or float(cards.get("BSCALE", "1")) != 1.0:
        fail("FITS BZERO/BSCALE present")
    if len(blob) != off + -(-2 * N // 2880) * 2880:
        fail(f"FITS size {len(blob)} not header {off} + padded data")
    vals = struct.unpack(">%dh" % N, blob[off:off + 2 * N])
    return struct.pack("<%dh" % N, *vals)


def stats(vals):
    s = sorted(vals)
    med = s[N // 2]
    hist = {}
    for v in vals:
        hist[v] = hist.get(v, 0) + 1
    top_v, top_n = max(hist.items(), key=lambda kv: (kv[1], -kv[0]))
    return {
        "min": s[0], "max": s[-1], "median": med, "distinct": len(hist),
        "zero_count": hist.get(0, 0), "negative_count": sum(1 for v in s if v < 0),
        "top_value": top_v, "top_fraction": round(top_n / N, 6),
        "hit_fraction_med_plus_50": round(sum(1 for v in vals if v > med + 50) / N, 6),
    }


def border_zero(vals):
    z = 0
    for y in range(512):
        if y >= 510:
            z += sum(1 for v in vals[y * 512:(y + 1) * 512] if v == 0)
        else:
            z += (vals[y * 512] == 0) + (vals[y * 512 + 1] == 0)
    return z


def largest_saturated_region(vals, side=512, thresh=SAT_DN):
    """Size of the largest 8-connected region of pixels >= thresh (line-major)."""
    hot = {i for i, v in enumerate(vals) if v >= thresh}
    best = 0
    while hot:
        stack = [hot.pop()]
        size = 0
        while stack:
            i = stack.pop()
            size += 1
            y, x = divmod(i, side)
            for dy in (-1, 0, 1):
                yy = y + dy
                if yy < 0 or yy >= side:
                    continue
                for dx in (-1, 0, 1):
                    xx = x + dx
                    if 0 <= xx < side:
                        j = yy * side + xx
                        if j in hot:
                            hot.remove(j)
                            stack.append(j)
        best = max(best, size)
    return best


def withhold_reason(st, vals):
    if st["negative_count"]:
        return "negative"
    if st["max"] <= st["min"]:
        return "constant"
    if border_zero(vals) != 2044:
        return "border"
    if st["zero_count"] > N // 2:
        return "mostly_zero"
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = a.data_root
    dl = os.path.join(root, "downloads", DATASET_ID)
    with open(os.path.join(a.recipe, "frames.tsv"), encoding="utf-8") as f:
        lines = f.read().splitlines()
    cols = lines[0].split("\t")
    inv = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l]
    idx_blob = open(os.path.join(dl, "INDEX.TAB"), "rb").read()
    if hashlib.md5(idx_blob).hexdigest() != INDEX_MD5:
        fail("INDEX.TAB MD5")
    index_md5 = {}
    for line in idx_blob.decode("ascii").splitlines()[1:]:
        parts = [p.strip().strip('"').strip() for p in line.split(",")]
        index_md5[parts[6]] = parts[8]
    excluded = set()
    with open(os.path.join(a.recipe, "excluded.tsv"), encoding="utf-8") as f:
        for l in f.read().splitlines()[1:]:
            excluded.add(l.split("\t")[0])
    if excluded & {r["product_id"] for r in inv}:
        fail("errata-excluded product present in frames.tsv")

    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    by_product = {r["product_id"]: r for r in rows}
    if len(by_product) != len(rows):
        fail("duplicate products in index")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    on_disk = set(os.listdir(sdir))
    expect_files = {os.path.basename(r["sample_path"]) for r in rows}
    if on_disk != expect_files:
        fail(f"stray or missing sample files: {sorted(on_disk ^ expect_files)[:5]}")

    withheld = {}
    total_bytes = 0
    max_sat = (0, None)
    for n, r in enumerate(inv, 1):
        p = r["product_id"]
        lbl = open(os.path.join(dl, "lbl", p + ".LBL"), "rb").read()
        lmd5 = hashlib.md5(lbl).hexdigest()
        if lmd5 != r["label_md5"] or index_md5.get(f"{r['rel_dir']}/{p}.LBL") != lmd5:
            fail(f"{p}: label MD5 vs frames.tsv / INDEX.TAB")
        text = lbl.decode("ascii")
        for k, v in SCOPE.items():
            if label_value(text, k) != v:
                fail(f"{p}: label {k}={label_value(text, k)!r}")
        if not re.search(r'\^IMAGE\s*=\s*\(\s*"' + re.escape(p) + r'\.FIT"\s*,\s*2881\s*<BYTES>\s*\)', text):
            fail(f"{p}: ^IMAGE pointer")
        fit = open(os.path.join(dl, "fit", p + ".FIT"), "rb").read()
        if hashlib.md5(fit).hexdigest() != label_fit_md5(text) or label_fit_md5(text) != r["fit_md5"]:
            fail(f"{p}: FIT MD5")
        _, off = fits_cards(fit)
        if off != 2880:
            fail(f"{p}: FITS data offset {off} != label ^IMAGE 2881-1")
        le = decode_independent(fit)
        vals = struct.unpack("<%dh" % N, le)
        st = stats(vals)
        why = withhold_reason(st, vals)
        if why:
            withheld[p] = why
            if p in by_product:
                fail(f"{p}: should have been withheld ({why})")
            continue
        ir = by_product.get(p)
        if ir is None:
            fail(f"{p}: missing from index although it passes the policy")
        sp = os.path.join(root, ir["sample_path"])
        sample = open(sp, "rb").read()
        if sample != le:
            fail(f"{p}: sample bytes differ from independent decode")
        if ir["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{p}.i16":
            fail(f"{p}: sample_path")
        fixed = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                 "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                 "sample_size_bytes": 2 * N, "value_count": N, "orbit": int(r["orbit"]),
                 "exposure_s": r["exposure_s"], "start_time": r["start_time"],
                 "source_fit_md5": r["fit_md5"], "sample_sha256": hashlib.sha256(sample).hexdigest()}
        fixed.update(st)
        for k, v in fixed.items():
            if ir.get(k) != v:
                fail(f"{p}: index {k}={ir.get(k)!r} expected {v!r}")
        if st["distinct"] < 32 or st["top_fraction"] > 0.5 or st["max"] - st["min"] <= 0:
            fail(f"{p}: degenerate sample {st}")
        sat = largest_saturated_region(vals)
        if sat > SAT_MAX_REGION:
            fail(f"{p}: non-radiation saturated region ({sat} connected px >= {SAT_DN} DN)")
        if sat > max_sat[0]:
            max_sat = (sat, p)
        total_bytes += len(sample)
        if n % 100 == 0:
            print(f"verified {n}/{len(inv)}")

    stats_doc = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json")))
    if {d["product_id"] for d in stats_doc["dropped"]} != set(withheld):
        fail(f"withheld set differs: build {[d['product_id'] for d in stats_doc['dropped']]} verify {sorted(withheld)}")
    man = tomllib.loads(open(os.path.join(a.recipe, "manifest.toml"), encoding="utf-8").read())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    print(f"largest saturated region (>= {SAT_DN} DN, 8-connected): {max_sat[0]} px in {max_sat[1]}")
    print(f"verify ok: {len(rows)} samples, {len(withheld)} withheld {withheld}, {total_bytes} bytes")


if __name__ == "__main__":
    main()
