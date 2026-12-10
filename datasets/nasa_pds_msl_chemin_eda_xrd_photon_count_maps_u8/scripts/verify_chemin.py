#!/usr/bin/env python3
"""Independent verifier for nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8.

Does not import chemin.py. For every pinned product it re-reads the detached
PDS3 label with a separate keyword scanner, derives the image offset from
^IMAGE and the image size from LINES x LINE_SAMPLES x SAMPLE_BITS/8, slices
the image from the .img, re-applies the same quality policy (Counter-based)
and duplicate rules (identical IMAGE bytes, or identical housekeeping
(TIME, RAW_FRAME_NUMBER) acquisition key, or non-zero-pixel containment
|A & B| / min(|A|, |B|) >= 0.6 with an earlier kept frame; first kept
occurrence wins),
byte-compares with the emitted sample, and checks the index rows and the
manifest totals. Rejects constant or degenerate samples.
"""
import argparse
import csv
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "nasa_pds_msl_chemin_eda_xrd_photon_count_maps_u8"
SERIES_ID = "chemin_eda_coka_photon_count_map_u8"
MIN_NONZERO = 1000
MIN_DISTINCT = 3
CONTAINMENT_MAX = 0.6
# Independent mask representation (differs from chemin.py's bit-string one):
# one byte per pixel, 0x00 for zero and 0x01 for non-zero, read as a big int,
# so AND + bit_count counts pixels that are non-zero in both frames.
_ONE_TABLE = bytes([0] + [1] * 255)


def nz_mask(image):
    return int.from_bytes(image.translate(_ONE_TABLE), "little")


def containment(m1, n1, m2, n2):
    return (m1 & m2).bit_count() / min(n1, n2)


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def label_facts(text):
    """Flat keyword scan; IMAGE-object keywords are read inside its block."""
    body = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    body = re.split(r"(?m)^END\s*$", body)[0]

    def key(name, src=body):
        m = re.search(r"(?m)^\s*" + re.escape(name) + r"\s*=\s*(.+?)\s*$", src)
        if not m:
            fail(f"label lacks {name}")
        return m.group(1).strip().strip('"').strip()

    m = re.search(r"(?ms)^\s*OBJECT\s*=\s*IMAGE\s*$(.*?)^\s*END_OBJECT\s*=\s*IMAGE\s*$", body)
    if not m:
        fail("label lacks IMAGE object")
    img = m.group(1)
    ptr = re.search(r'\^IMAGE\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*<BYTES>\s*\)', body)
    if not ptr:
        fail("label lacks byte-offset ^IMAGE pointer")
    objs = re.findall(r"(?m)^\s*OBJECT\s*=\s*(\w+)", body)
    return {
        "record_bytes": int(key("RECORD_BYTES")),
        "product_type": key("PRODUCT_TYPE"),
        "apid_name": key("APPLICATION_PROCESS_NAME"),
        "status": key("MSL:PRODUCT_COMPLETION_STATUS"),
        "sol": int(key("PLANET_DAY_NUMBER")),
        "image_file": ptr.group(1),
        "image_offset": int(ptr.group(2)) - 1,
        "lines": int(key("LINES", img)),
        "samples": int(key("LINE_SAMPLES", img)),
        "sample_type": key("SAMPLE_TYPE", img),
        "sample_bits": int(key("SAMPLE_BITS", img)),
        "objects": sorted(objs),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    root = Path(a.data_root).resolve()
    ddir = root / "downloads" / DATASET_ID
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    rows = list(csv.DictReader(open(recipe / "sources.tsv", encoding="utf-8", newline=""), delimiter="\t"))
    index = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    summary = json.loads((root / "filtered" / DATASET_ID / "build_summary.json").read_text(encoding="utf-8"))

    expected, dropped, first_seen, first_key, kept_masks = [], [], set(), set(), []
    for r in rows:
        pid = r["product_id"]
        lraw = (ddir / (pid + ".lbl")).read_bytes()
        iraw = (ddir / (pid + ".img")).read_bytes()
        if hashlib.md5(lraw).hexdigest() != r["lbl_md5"] or hashlib.md5(iraw).hexdigest() != r["img_md5"]:
            fail(f"{pid}: MD5 differs from volume manifest pin")
        f = label_facts(lraw.decode("ascii"))
        if (f["product_type"], f["apid_name"], f["status"]) != ("CHEMIN_EDA", "ChmnDiffractionAll", "COMPLETE_CHECKSUM_PASS"):
            fail(f"{pid}: label identity {f}")
        if f["image_file"].lower() != pid + ".img" or f["sol"] != int(r["sol"]):
            fail(f"{pid}: label pointer/sol mismatch")
        if (f["sample_type"], f["sample_bits"], f["lines"], f["samples"]) != ("MSB_UNSIGNED_INTEGER", 8, 582, 600):
            fail(f"{pid}: image layout {f}")
        if f["objects"] != ["HOUSEKEEPING_TABLE", "IMAGE"]:
            fail(f"{pid}: objects {f['objects']}")
        nbytes = f["lines"] * f["samples"] * f["sample_bits"] // 8
        if len(iraw) != f["record_bytes"] or f["image_offset"] + nbytes != len(iraw) or f["image_offset"] != 300:
            fail(f"{pid}: image does not end the record")
        image = iraw[f["image_offset"]:f["image_offset"] + nbytes]
        c = Counter(image)
        nonzero = len(image) - c.get(0, 0)
        if nonzero < MIN_NONZERO or len(c) < MIN_DISTINCT:
            dropped.append(pid.upper())
            continue
        h = hashlib.sha256(image).digest()
        if h in first_seen:  # re-downlinked identical frame: only the first is kept
            dropped.append(pid.upper())
            continue
        # Housekeeping acquisition key, read directly from the 300-byte table:
        # TIME (BE uint32 at 192:196), RAW_FRAME_NUMBER (BE uint16 at 218:220).
        acq = (struct.unpack(">I", iraw[192:196])[0], struct.unpack(">H", iraw[218:220])[0])
        if acq in first_key:  # re-processed/re-downlinked stored minor frame
            dropped.append(pid.upper())
            continue
        m = nz_mask(image)
        if m.bit_count() != nonzero:
            fail(f"{pid}: mask popcount disagrees with Counter")
        if any(containment(m, nonzero, km, kn) >= CONTAINMENT_MAX for km, kn in kept_masks):
            dropped.append(pid.upper())  # re-processed copy of an earlier kept frame
            continue
        kept_masks.append((m, nonzero))
        first_seen.add(h)
        first_key.add(acq)
        expected.append((r, image, c, acq))

    if sorted(d["product_id"].upper() for d in summary["dropped"]) != sorted(dropped):
        fail(f"dropped set differs: build={summary['dropped']} verify={dropped}")
    if len(index) != len(expected):
        fail(f"index rows {len(index)} != expected samples {len(expected)}")
    on_disk = sorted(p.name for p in sdir.glob("*.u8"))
    if len(on_disk) != len(expected) or list(sdir.iterdir()).__len__() != len(expected):
        fail(f"sample directory holds {len(on_disk)} files, expected {len(expected)}")

    sols, total, zero_fracs, digests, keys = set(), 0, [], set(), set()
    for row, (r, image, c, acq) in zip(index, expected):
        name = f"{int(r['ordinal']):04d}_sol{int(r['sol']):05d}_{r['product_id']}.u8"
        want_path = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": want_path,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(image), "value_count": len(image),
            "shape": [582, 600], "product_id": r["product_id"].upper(), "sol": int(r["sol"]),
            "min": min(c), "max": max(c), "sha256": hashlib.sha256(image).hexdigest(),
        }
        for k, v in checks.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} expected {v!r}")
        data = (root / want_path).read_bytes()
        if data != image:
            fail(f"{name}: sample bytes differ from independent decode")
        if len(c) < MIN_DISTINCT or max(c) == min(c):
            fail(f"{name}: degenerate sample")
        if acq in keys:
            fail(f"{name}: housekeeping (TIME, RAW_FRAME_NUMBER) {acq} shared with an earlier emitted sample")
        keys.add(acq)
        digests.add(checks["sha256"])
        sols.add(int(r["sol"]))
        total += len(data)
        zero_fracs.append(c.get(0, 0) / len(image))
    if len(digests) != len(expected):
        fail("duplicate sample payloads")
    # Hard check on the emitted files themselves: no two samples may be
    # content near-copies (non-zero-pixel containment >= CONTAINMENT_MAX).
    emitted = []
    for row in index:
        data = (root / row["sample_path"]).read_bytes()
        m = nz_mask(data)
        n = m.bit_count()
        for j, (pm, pn, ppath) in enumerate(emitted):
            cont = containment(m, n, pm, pn)
            if cont >= CONTAINMENT_MAX:
                fail(f"{row['sample_path']}: non-zero-pixel containment {cont:.3f} with emitted {ppath}")
        emitted.append((m, n, row["sample_path"]))

    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest primary series")
    if prim[0]["sample_count"] != len(expected) or prim[0]["total_size_bytes"] != total:
        fail(f"manifest totals {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} != realized {len(expected)}/{total}")
    if total > 1_000_000_000:
        fail("primary output above 1 GB cap")
    zero_fracs.sort()
    print(f"verify_ok samples={len(expected)} dropped={len(dropped)} bytes={total} sols={len(sols)} "
          f"sol_range={min(sols)}-{max(sols)} zero_fraction min/median/max="
          f"{zero_fracs[0]:.3f}/{zero_fracs[len(zero_fracs) // 2]:.3f}/{zero_fracs[-1]:.3f}")


if __name__ == "__main__":
    main()
