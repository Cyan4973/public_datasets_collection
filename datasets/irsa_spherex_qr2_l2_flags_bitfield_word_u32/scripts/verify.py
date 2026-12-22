#!/usr/bin/env python3
"""Independent verifier: re-walks every local header/FLAGS range with its own card parser,
byte-swaps the FLAGS data with a different method than build.py (slice interleave vs
array.byteswap), byte-compares each sample, recomputes statistics, bit counts and the header
N_<flag> cross-check from the stored little-endian uint32, re-applies the selection and content
rule, and checks index, manifest and scope."""
from __future__ import annotations

import argparse
import collections
import csv
import hashlib
import json
import re
import sys
import tomllib
from pathlib import Path

DATASET_ID = "irsa_spherex_qr2_l2_flags_bitfield_word_u32"
SERIES_ID = "spherex_qr2_d1_l2_flags_word_u32"
SIDE = 2040
VALUES = SIDE * SIDE
NBYTES = VALUES * 4
EXPECTED_GROUPS = 34
MODAL_MAX = 0.80
# Second, independently typed copy of the QR2 l2b-v20 bit definitions (MP_<name> = bit).
BITS = {"TRANSIENT": 0, "OVERFLOW": 1, "SUR_ERROR": 2, "PHANTOM": 4, "REFERENCE": 5, "NONFUNC": 6,
        "DICHROIC": 7, "MISSING_DATA": 9, "HOT": 10, "COLD": 11, "FULLSAMPLE": 12, "PHANMISS": 14,
        "NONLINEAR": 15, "PERSIST": 17, "OUTLIER": 19, "SOURCE": 21}
N_TO_FLAG = {"MISSING": "MISSING_DATA"}
CARD_RE = re.compile(r"^(HIERARCH [A-Z0-9_ -]+?|[A-Z0-9_-]{1,8})\s*=\s*('(?:[^']|'')*'|[^/]*)")
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]

errors: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)
    print(f"ERROR {msg}")


def hdu_header(buf: bytes, start: int) -> tuple[dict, int]:
    """Second implementation: regex over 80-char cards up to END; values kept as stripped text."""
    cards = {}
    pos = start
    while True:
        if pos + 80 > len(buf) or pos - start > 64 * 2880:
            raise ValueError("no END card")
        card = buf[pos:pos + 80].decode("ascii")
        pos += 80
        if card.rstrip() == "END":
            break
        m = CARD_RE.match(card)
        if m:
            raw = m.group(2).strip()
            cards[m.group(1).strip()] = raw[1:-1].replace("''", "'").rstrip() if raw.startswith("'") else raw
    data = ((pos - 1) // 2880 + 1) * 2880
    if buf[pos:data].strip(b" "):
        raise ValueError("non-blank header padding")
    return cards, data


def swap_be32(src: bytes) -> bytes:
    out = bytearray(len(src))
    out[0::4] = src[3::4]
    out[1::4] = src[2::4]
    out[2::4] = src[1::4]
    out[3::4] = src[0::4]
    return bytes(out)


def stats(payload: bytes) -> dict:
    vals = memoryview(payload).cast("I")
    hist = collections.Counter(vals)
    top = max(hist.values())
    modal = min(w for w, c in hist.items() if c == top)
    bitc = {name: sum(c for w, c in hist.items() if (w >> b) & 1) for name, b in BITS.items()}
    defined = 0
    for b in BITS.values():
        defined |= 1 << b
    return {"distinct_words": len(hist), "min_word": min(hist), "max_word": max(hist), "modal_word": modal,
            "modal_share": top / len(vals), "zero_share": hist.get(0, 0) / len(vals), "bit_counts": bitc,
            "undefined": sum(c for w, c in hist.items() if w & ~defined)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data, recipe = Path(a.data_dir), Path(a.recipe_dir)
    if sys.byteorder != "little":
        raise SystemExit("FATAL little-endian host required")
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("FATAL manifest must declare exactly the one FLAGS series")
    ser = series[0]
    dl = data / "downloads" / DATASET_ID
    with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        srows = list(csv.DictReader(fh, delimiter="\t"))
    sources = {r["name"]: r for r in srows}
    with (dl / "download_plan.tsv").open(encoding="utf-8", newline="") as fh:
        plan = {r["name"]: r for r in csv.DictReader(fh, delimiter="\t")}
    with (dl / "rejected.tsv").open(encoding="utf-8", newline="") as fh:
        rejected = {(r["name"], r["etag"]): float(r["modal_share"]) for r in csv.DictReader(fh, delimiter="\t")}
    rows = [json.loads(line) for line in (data / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]

    if len(rows) != EXPECTED_GROUPS or len(plan) != EXPECTED_GROUPS:
        err(f"expected {EXPECTED_GROUPS} index rows and plan rows, got {len(rows)} / {len(plan)}")
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    if sorted(p.name for p in out_dir.glob("*")) != sorted(Path(r["sample_path"]).name for r in rows):
        err("sample directory contents differ from the index")

    groups = collections.Counter()
    digests = set()
    total = 0
    shares = []
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                err(f"index row missing {k}")
        name = r.get("source_file", "")
        src, pl = sources.get(name), plan.get(name)
        if src is None or pl is None:
            err(f"index row for unpinned/unplanned file {name}")
            continue
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r["value_count"], r["sample_size_bytes"]) != (
                DATASET_ID, SERIES_ID, "uint", 32, "little", 4, VALUES, NBYTES):
            err(f"{name}: index type/size fields wrong")
        stem = name[:-5]
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.u32":
            err(f"{name}: unexpected sample_path {r['sample_path']}")
        # selection rule: lowest rank of the group not rejected by the content rule
        for s in srows:
            if s["week_group"] == src["week_group"] and int(s["rank"]) < int(src["rank"]):
                if rejected.get((s["name"], s["etag"]), 0.0) < MODAL_MAX:
                    err(f"{name}: lower-rank candidate {s['name']} has no content-rule rejection")
        hbuf = (dl / "headers" / f"{stem}.primary_image_hdr.fits").read_bytes()
        fbuf = (dl / "flags_hdu" / f"{stem}.flags_hdu.fits").read_bytes()
        if hashlib.sha256(hbuf).hexdigest() != pl["headers_sha256"] or \
                hashlib.sha256(fbuf).hexdigest() != pl["flags_sha256"]:
            err(f"{name}: download SHA-256 differs from download_plan.tsv")
        try:
            prim, p_end = hdu_header(hbuf, 0)
            img, i_end = hdu_header(hbuf, p_end)
            fl, f_data = hdu_header(fbuf, 0)
        except (ValueError, UnicodeDecodeError) as exc:
            err(f"{name}: header walk failed: {exc}")
            continue
        if prim.get("SIMPLE") != "T" or prim.get("NAXIS") != "0" or prim.get("VERSION") != "6.4+psffix1":
            err(f"{name}: PRIMARY header unexpected")
        want_img = {"XTENSION": "IMAGE", "EXTNAME": "IMAGE", "BITPIX": "-32", "NAXIS1": str(SIDE),
                    "NAXIS2": str(SIDE), "DETECTOR": "1", "L1DQAFLG": "Pass", "L2DQAFLG": "Pass",
                    "HIERARCH NON_SURVEY": "False", "OBSID": src["obsid"]}
        for k, v in want_img.items():
            if img.get(k) != v:
                err(f"{name}: IMAGE {k}={img.get(k)!r} expected {v!r}")
        if i_end != len(hbuf) or i_end + NBYTES != int(src["flags_hdr_offset"]):
            err(f"{name}: IMAGE data offset {i_end} inconsistent with the FLAGS offset pin")
        want_fl = {"XTENSION": "IMAGE", "EXTNAME": "FLAGS", "EXTTYPE": "MASK", "BITPIX": "32", "NAXIS": "2",
                   "NAXIS1": str(SIDE), "NAXIS2": str(SIDE), "PCOUNT": "0", "GCOUNT": "1",
                   "DATE-OBS": img.get("DATE-OBS")}
        for k, v in want_fl.items():
            if fl.get(k) != v:
                err(f"{name}: FLAGS {k}={fl.get(k)!r} expected {v!r}")
        if any(k in fl for k in ("BZERO", "BSCALE", "BLANK", "ZIMAGE")):
            err(f"{name}: FLAGS carries scaling/compression cards")
        mp = {k[len("HIERARCH MP_"):] if k.startswith("HIERARCH ") else k[3:]: int(v)
              for k, v in fl.items() if k.startswith(("HIERARCH MP_", "MP_"))}
        if mp != BITS:
            err(f"{name}: MP_* bit definitions differ: {mp}")
        if f_data + NBYTES != len(fbuf) or f_data != int(src["flags_hdr_len"]):
            err(f"{name}: FLAGS data offset {f_data} / length {len(fbuf)} inconsistent")
        sample = (data / r["sample_path"]).read_bytes()
        if swap_be32(fbuf[f_data:f_data + NBYTES]) != sample:
            err(f"{name}: sample bytes differ from the re-derived FLAGS data")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != r.get("sha256"):
            err(f"{name}: sample SHA-256 differs from index")
        if digest in digests:
            err(f"{name}: duplicate sample")
        digests.add(digest)
        st = stats(sample)
        if st["max_word"] >= 1 << 22 or st["undefined"]:
            err(f"{name}: words outside the defined bit field (max {st['max_word']:#x}, undefined {st['undefined']})")
        ncards = {k[len("HIERARCH L2 N_"):]: int(v) for k, v in fl.items() if k.startswith("HIERARCH L2 N_")}
        if len(ncards) != 11:
            err(f"{name}: expected 11 N_<flag> count cards, got {sorted(ncards)}")
        for nm, cnt in ncards.items():
            if st["bit_counts"][N_TO_FLAG.get(nm, nm)] != cnt:
                err(f"{name}: N_{nm}={cnt} but stored words set that bit in {st['bit_counts'][N_TO_FLAG.get(nm, nm)]}")
        for k in ("distinct_words", "min_word", "max_word", "modal_word", "bit_counts"):
            if st[k] != r.get(k):
                err(f"{name}: {k} recomputed {st[k]!r} != index {r.get(k)!r}")
        for k in ("modal_share", "zero_share"):
            if abs(st[k] - r.get(k, -1)) > 1e-6:
                err(f"{name}: {k} recomputed {st[k]} != index {r.get(k)}")
        if st["modal_share"] >= MODAL_MAX or st["distinct_words"] < 8 or st["zero_share"] == 1.0:
            err(f"{name}: degenerate or content-rule-failing image (modal share {st['modal_share']:.4f})")
        shares.append(st["modal_share"])
        groups[src["week_group"]] += 1
        total += len(sample)
        print(f"ok {name} rank={src['rank']} distinct={st['distinct_words']} modal={st['modal_word']:#x} "
              f"share={st['modal_share']:.4f} zero={st['zero_share']:.4f}")

    pinned_groups = {s["week_group"] for s in srows}
    if set(groups) != pinned_groups or len(groups) != EXPECTED_GROUPS or set(groups.values()) != {1}:
        err(f"week-group coverage wrong: {dict(groups)}")
    if ser["sample_count"] != len(rows) or ser["total_size_bytes"] != total:
        err(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
            f"!= realized {len(rows)}/{total}")
    if errors:
        raise SystemExit(f"FATAL verify failed with {len(errors)} error(s)")
    print(f"verify_ok samples={len(rows)} total_bytes={total} groups={len(groups)} "
          f"modal_share_min={min(shares):.4f} max={max(shares):.4f} rejected_candidates={len(rejected)}")


if __name__ == "__main__":
    main()
