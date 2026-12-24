#!/usr/bin/env python3
"""Resolve frames.tsv / excluded.tsv from INDEX.TAB and every SRU EDR label.

Authoring-time only (run by discover.sh, not by the pipeline).

Selection:
  1. INDEX.TAB rows whose FILE_SPECIFICATION_NAME is under DATA/SRU_EDR/
     (1,160 of 1,199; the 39 SRU_COUNTRATE_TABLE products are not images).
  2. Label scope: sru.LABEL_REQUIRED (TARGET_NAME "DARK SKY", RATIONALE_DESC
     exactly "Radiation", JNO:TDI_ON "NO", 512x512, 16-bit MSB_INTEGER,
     OFFSET 0, SCALING_FACTOR 1.0) and ^IMAGE at byte 2881.
  3. ERRATA.TXT (publication 2025-10-14): frames that the SRU team flags for
     corrupted pixel values or stray-light contamination are excluded and
     listed in excluded.tsv.  Frames whose only erratum is missing rows
     (zero-filled gaps) are kept, as are unlisted zero-row truncations.
  4. Inspection (INSPECTION_EXCLUDE): two frames that ERRATA.TXT does not
     list but that byte inspection shows are not radiation-hit material are
     excluded too and listed in excluded.tsv with an "inspection:" reason:
     a stray-light saturation band in orbit 45 (bracketed in time by the
     ERRATA orbit-45 stray-light frames) and a bright-source saturation bleed
     column in orbit 40 (analogous to the ERRATA Callisto exclusion).
     verify_sru.py guards the signature: no kept frame may contain an
     8-connected region of more than 1,000 pixels >= 10,000 DN.
"""
import argparse
import collections
import hashlib
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sru  # noqa: E402

# Product stems (version suffix dropped) from ERRATA.TXT 2025-10-14.
ERRATA_EXCLUDE = {}
for stems, why in [
    (["SRU_1_2022272T153032_45", "SRU_1_2022272T165602_45",
      "SRU_1_2022272T150031_45", "SRU_1_2022272T171432_45"],
     "errata: stray-light contamination (attitude adjustment, orbit 45)"),
    (["SRU_1_2022272T093649_45"], "errata: first row contains corrupt values"),
    (["SRU_1_2022348T150021_47", "SRU_1_2022348T160013_47", "SRU_1_2022348T170005_47",
      "SRU_1_2022348T180028_47", "SRU_1_2022348T190021_47", "SRU_1_2022348T200013_47",
      "SRU_1_2022348T210005_47", "SRU_1_2022348T220028_47", "SRU_1_2022348T231812_47",
      "SRU_1_2022349T000013_47", "SRU_1_2022349T024013_47", "SRU_1_2022349T033003_47",
      "SRU_1_2022349T034815_47", "SRU_1_2022349T040533_47", "SRU_1_2022349T042243_47",
      "SRU_1_2022349T045427_47", "SRU_1_2022349T043922_47"],
     "errata: orbit 47 mass-memory corruption, nonsensically high/low pixel values"),
    (["SRU_1_2023212T040407_53", "SRU_1_2023212T044458_53"],
     "errata: stray-light corruption (orbit 53)"),
    (["SRU_1_2023288T055525_55", "SRU_1_2023288T063032_55",
      "SRU_1_2023288T070450_55", "SRU_1_2023288T074057_55"],
     "errata: stray-light corruption (orbit 55)"),
    (["SRU_1_2024100T020011_60"], "errata: saturated pixels from Callisto in the field of view"),
    (["SRU_1_2024296T143015_66", "SRU_1_2024296T154903_66",
      "SRU_1_2024296T180419_66", "SRU_1_2024296T182617_66"],
     "errata: onboard corruption, anomalously high pixel values (orbit 66)"),
    (["SRU_1_2025159T183029_73", "SRU_1_2025159T192032_73", "SRU_1_2025159T202604_73",
      "SRU_1_2025159T204433_73", "SRU_1_2025159T210203_73"],
     "errata: onboard corruption, anomalously high pixel values (orbit 73)"),
    (["SRU_1_2025191T213016_74", "SRU_1_2025191T214748_74", "SRU_1_2025191T220505_74",
      "SRU_1_2025191T222253_74", "SRU_1_2025191T224012_74", "SRU_1_2025192T053013_74",
      "SRU_1_2025192T073002_74", "SRU_1_2025192T083014_74", "SRU_1_2025192T093106_74",
      "SRU_1_2025192T114046_74", "SRU_1_2025192T124555_74", "SRU_1_2025192T133430_74",
      "SRU_1_2025192T135523_74"],
     "errata: onboard corruption, corrupted pixel values (orbit 74)"),
]:
    for s in stems:
        ERRATA_EXCLUDE[s] = why

# Not in ERRATA.TXT; excluded after byte inspection of the built frames
# (largest 8-connected region of pixels >= 10,000 DN; every other in-scope
# frame tops out at 74 px).
INSPECTION_EXCLUDE = {
    "SRU_1_2022272T160032_45":
        "inspection: stray-light saturation band (rows ~448-509, one connected region of "
        "15,813 px >= 10,000 DN at the ~15,100 DN plateau of the ERRATA orbit-45 "
        "stray-light frames 153032/165602 that bracket it in time); not ERRATA-listed",
    "SRU_1_2022055T120030_40":
        "inspection: bright-source saturation bleed column (~5 columns x full height, one "
        "connected region of 2,605 px >= 10,000 DN), analogous to the ERRATA "
        "Callisto-saturation exclusion; not ERRATA-listed",
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", required=True)
    ap.add_argument("--labels", required=True)
    ap.add_argument("--out-frames", required=True)
    ap.add_argument("--out-excluded", required=True)
    a = ap.parse_args()
    data = open(a.index, "rb").read()
    if hashlib.md5(data).hexdigest() != sru.INDEX_MD5:
        raise SystemExit("INDEX.TAB MD5 mismatch")
    frames, excluded = [], []
    scope = collections.Counter()
    seen_errata = set()
    seen_inspection = set()
    for line in data.decode("ascii").splitlines()[1:]:
        f = [x.strip().strip('"').strip() for x in line.split(",")]
        spec, lmd5 = f[6], f[8]
        if not spec.startswith("DATA/SRU_EDR/"):
            scope["not SRU_EDR (count-rate table)"] += 1
            continue
        rel_dir, name = spec.rsplit("/", 1)
        product = name[:-4]
        lpath = os.path.join(a.labels, name)
        ldata = open(lpath, "rb").read()
        if hashlib.md5(ldata).hexdigest() != lmd5:
            raise SystemExit(f"{name}: label MD5 differs from INDEX.TAB")
        kv = sru.parse_label(ldata.decode("ascii"))
        bad = sru.label_failures(kv, product)
        if bad:
            key = "; ".join(b.split(" (")[0] for b in bad if not b.startswith(("LINES", "SAMPLE")))
            scope[key or "; ".join(bad)] += 1
            continue
        stem = re.sub(r"_V[0-9]+$", "", product)
        row = {
            "product_id": product,
            "rel_dir": rel_dir,
            "orbit": sru.unquote(kv["ORBIT_NUMBER"]),
            "start_time": sru.unquote(kv["START_TIME"]),
            "exposure_s": sru.exposure_seconds(kv["EXPOSURE_DURATION"]),
            "label_md5": lmd5,
            "fit_md5": sru.unquote(kv["MD5_CHECKSUM"]),
        }
        if stem in ERRATA_EXCLUDE:
            seen_errata.add(stem)
            excluded.append((product, ERRATA_EXCLUDE[stem]))
            continue
        if stem in INSPECTION_EXCLUDE:
            seen_inspection.add(stem)
            excluded.append((product, INSPECTION_EXCLUDE[stem]))
            continue
        frames.append(row)
    frames.sort(key=lambda r: (r["start_time"], r["product_id"]))
    with open(a.out_frames, "w", encoding="utf-8") as fo:
        fo.write("\t".join(sru.INV_COLS) + "\n")
        for r in frames:
            fo.write("\t".join(r[c] for c in sru.INV_COLS) + "\n")
    with open(a.out_excluded, "w", encoding="utf-8") as fo:
        fo.write("product_id\treason\n")
        for p, why in sorted(excluded):
            fo.write(f"{p}\t{why}\n")
    if seen_inspection != set(INSPECTION_EXCLUDE):
        raise SystemExit(f"inspection stems not in scope: {sorted(set(INSPECTION_EXCLUDE) - seen_inspection)}")
    print(f"frames {len(frames)}; excluded in scope {len(excluded)} "
          f"(errata {len(excluded) - len(seen_inspection)}, inspection {len(seen_inspection)})")
    print("errata stems not in scope (other target/rationale/TDI):",
          sorted(set(ERRATA_EXCLUDE) - seen_errata))
    for k, v in scope.most_common():
        print(f"  out of scope {v:4d}: {k}")
    ex = collections.Counter(r["exposure_s"] for r in frames)
    print("exposure:", sorted(ex.items(), key=lambda kv: float(kv[0])))


if __name__ == "__main__":
    main()
