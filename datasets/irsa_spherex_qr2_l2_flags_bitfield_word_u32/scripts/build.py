#!/usr/bin/env python3
"""Decode the FLAGS extension of each selected local SPHEREx QR2 L2 file into raw LE uint32."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import spherex_flags as sf  # noqa: E402

DATASET_ID = "irsa_spherex_qr2_l2_flags_bitfield_word_u32"
SERIES_ID = "spherex_qr2_d1_l2_flags_word_u32"
EXPECTED_GROUPS = 34


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL {msg}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data, recipe = Path(a.data_dir), Path(a.recipe_dir)
    dl = data / "downloads" / DATASET_ID
    out_dir = data / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data / "index" / DATASET_ID
    filt_dir = data / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*"):
        old.unlink()

    with (recipe / "sources.tsv").open(encoding="utf-8", newline="") as fh:
        sources = {r["name"]: r for r in csv.DictReader(fh, delimiter="\t")}
    with (dl / "download_plan.tsv").open(encoding="utf-8", newline="") as fh:
        plan = list(csv.DictReader(fh, delimiter="\t"))
    with (dl / "rejected.tsv").open(encoding="utf-8", newline="") as fh:
        rejected = {(r["name"], r["etag"]): r for r in csv.DictReader(fh, delimiter="\t")}
    groups = sorted({r["week_group"] for r in sources.values()})
    if len(groups) != EXPECTED_GROUPS or [p["week_group"] for p in plan] != groups:
        fail("download_plan.tsv does not select exactly one file per pinned week group, in order")

    index, stats_all, seen = [], [], {}
    for p in plan:
        name = p["name"]
        r = sources.get(name)
        if r is None or r["week_group"] != p["week_group"] or r["rank"] != p["rank"] or r["etag"] != p["etag"]:
            fail(f"{name}: plan row does not match sources.tsv")
        # The selection must be the lowest rank not rejected by the content rule.
        for lower in (s for s in sources.values() if s["week_group"] == r["week_group"]
                      and int(s["rank"]) < int(r["rank"])):
            rej = rejected.get((lower["name"], lower["etag"]))
            if rej is None or float(rej["modal_share"]) < sf.MODAL_SHARE_MAX:
                fail(f"{name}: lower rank {lower['name']} was not rejected by the content rule")
        stem = name[:-len(".fits")]
        hbuf = (dl / "headers" / f"{stem}.primary_image_hdr.fits").read_bytes()
        fbuf = (dl / "flags_hdu" / f"{stem}.flags_hdu.fits").read_bytes()
        if hashlib.sha256(hbuf).hexdigest() != p["headers_sha256"] or \
                hashlib.sha256(fbuf).hexdigest() != p["flags_sha256"]:
            fail(f"{name}: local bytes differ from the SHA-256 recorded in download_plan.tsv")
        if sf.sha256_bytes(hbuf) != r["headers_sha256"]:
            fail(f"{name}: PRIMARY+IMAGE header SHA-256 differs from sources.tsv")
        info = sf.walk_headers(hbuf)
        bad = sf.check_exposure(info, name)
        if bad or info["image_data_offset"] != len(hbuf) or info["flags_hdr_offset"] != int(r["flags_hdr_offset"]):
            fail(f"{name}: exposure regime {bad} / offsets")
        fl = sf.walk_flags(fbuf)
        if fl["header_len"] != int(r["flags_hdr_len"]) or len(fbuf) != fl["header_len"] + sf.DATA_BYTES:
            fail(f"{name}: FLAGS HDU length mismatch")
        if sf.sha256_bytes(fbuf[:fl["header_len"]]) != r["flags_header_sha256"]:
            fail(f"{name}: FLAGS header SHA-256 differs from sources.tsv")
        bad = sf.check_flags_header(fl, info["image"])
        if bad:
            fail(f"{name}: FLAGS header regime {bad}")
        words = sf.decode_be_i32(fbuf[fl["header_len"]:])
        st = sf.word_stats(words)
        probs = sf.semantic_problems(st, fl["cards"])
        if probs:
            fail(f"{name}: {probs}")
        if not sf.content_rule_ok(st):
            fail(f"{name}: selected file fails the content rule (modal share {st['modal_share']:.4f})")
        payload = words.tobytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest in seen:
            fail(f"{name}: duplicate of {seen[digest]}")
        seen[digest] = name
        out = out_dir / f"{stem}.u32"
        out.write_bytes(payload)
        h = info["image"]
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data)),
            "numeric_kind": "uint", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(payload), "value_count": len(words),
            "shape": [sf.NAXIS2, sf.NAXIS1], "axes": ["detector_row_y", "detector_column_x"],
            "source_file": name, "source_extension": "FLAGS", "week_group": r["week_group"],
            "selection_rank": int(r["rank"]), "pipeline_run": r["pipeline_run"], "obsid": h["OBSID"],
            "expidn": h["EXPIDN"], "detector": h["DETECTOR"], "date_obs": h["DATE-OBS"], "xposure_s": h["XPOSURE"],
            "crval1_deg": h["CRVAL1"], "crval2_deg": h["CRVAL2"], "gal_b_deg": float(r["gal_b"]),
            "distinct_words": st["distinct_words"], "min_word": st["min_word"], "max_word": st["max_word"],
            "modal_word": st["modal_word"], "modal_share": round(st["modal_share"], 6),
            "zero_share": round(st["zero_share"], 6), "bit_counts": st["bit_counts"],
            "sha256": digest,
        }
        index.append(row)
        stats_all.append({k: row[k] for k in ("source_file", "week_group", "selection_rank", "gal_b_deg",
                                               "distinct_words", "max_word", "modal_word", "modal_share",
                                               "zero_share", "bit_counts")})
        print(f"sample {stem} rank={r['rank']} b={float(r['gal_b']):.1f} distinct={st['distinct_words']} "
              f"max={st['max_word']:#x} modal={st['modal_word']:#x} share={st['modal_share']:.4f} "
              f"zero={st['zero_share']:.4f} source={st['bit_counts']['SOURCE'] / len(words):.4f}")

    tmp = idx_dir / "samples.jsonl.part"
    with tmp.open("w", encoding="utf-8") as fh:
        for row in index:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    tmp.replace(idx_dir / "samples.jsonl")
    (filt_dir / "ingest_stats.json").write_text(json.dumps(
        {"rejected_by_content_rule": list(rejected.values()), "samples": stats_all}, indent=1) + "\n")
    total = sum(r["sample_size_bytes"] for r in index)
    print(f"samples={len(index)} total_bytes={total} values={sum(r['value_count'] for r in index)} "
          f"rejected_candidates={len(rejected)}")


if __name__ == "__main__":
    main()
