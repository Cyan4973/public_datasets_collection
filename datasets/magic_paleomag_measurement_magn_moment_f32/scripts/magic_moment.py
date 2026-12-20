#!/usr/bin/env python3
"""Build float32 samples of MagIC measurements.magn_moment (one per contribution).

Selection (per contribution, measurements table, native row order):
  * a row whose cells are identical in every column to an earlier row of the
    same contribution is dropped (export defect; counted as duplicate_rows);
  * a row is a remanence step when its colon-separated method_codes contain
    at least one LP-DIR*, LP-PI* or LP-NRM code and no other LP- code, or, when
    it carries no LP- code at all, when every LT- code it carries is a
    zero-field demagnetization / NRM step (LT-NO, LT-AF-Z*, LT-T-Z*, LT-LT-Z,
    LT-M-Z*) and there is at least one such code. Hysteresis, FORC, backfield,
    IRM/ARM/TRM acquisition, anisotropy, susceptibility and other experiment
    rows are dropped;
  * empty magn_moment cells are skipped (counted);
  * contribution rejected when > 1% of the remanence values are <= 0,
    non-finite (signed/in-field data) or > 10 Am^2 (physically implausible;
    unconverted pAm^2 values); otherwise those rows are dropped;
  * precision regime: contribution kept only when >= 99% of its remaining
    values have <= 3 effective significant digits (rounding to 3 digits moves
    the value by <= 1e-12 relative, so float64 reprs of 3-digit values such as
    3.3400000000000004e-05 count as 3 digits); the (<= 1%) rows with more
    digits are dropped (counted);
  * unit sanity: median of the kept values must lie in [1e-13, 1e-1] Am^2;
  * at least 1,000 kept values;
  * exact duplicate value streams across contributions are emitted once
    (the most recently uploaded contribution wins);
  * near-duplicates (same specimens re-published under a later reference):
    contributions are visited by descending kept-value count (ties: newest
    timestamp first) and one is rejected when >= 25% of its distinct 5-grams
    of consecutive stored float32 values (uint32 bit patterns) already occur
    in the contributions kept so far.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import shutil
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "magic_paleomag_measurement_magn_moment_f32"
SERIES_ID = "magn_moment"
MIN_VALUES = 1000
MAX_NONPOS_FRACTION = 0.01
MIN_LOWPREC_FRACTION = 0.99
MAX_SIG_DIGITS = 3
MEDIAN_RANGE = (1e-13, 1e-1)
MAX_PLAUSIBLE_AM2 = 10.0
NEAR_DUP_NGRAM = 5
NEAR_DUP_CONTAINMENT = 0.25
ZERO_FIELD_LT = ("LT-NO", "LT-AF-Z", "LT-T-Z", "LT-LT-Z", "LT-M-Z")


def is_remanence_codes(codes: list[str]) -> bool:
    lp = [c for c in codes if c.startswith("LP-")]
    if lp:
        def ok(c: str) -> bool:
            return c == "LP-NRM" or c == "LP-DIR" or c.startswith("LP-DIR-") or c == "LP-PI" or c.startswith("LP-PI-")
        return all(ok(c) for c in lp)
    lt = [c for c in codes if c.startswith("LT-")]
    if not lt:
        return False
    return all(any(c == z or c.startswith(z + "-") for z in ZERO_FIELD_LT) for c in lt)


def sig_digits(token: str) -> int:
    """Printed significant digits of a decimal token (reported only)."""
    t = token.strip().lower().lstrip("+-")
    mant = t.split("e", 1)[0]
    has_point = "." in mant
    digits = mant.replace(".", "").lstrip("0")
    if not has_point:
        digits = digits.rstrip("0")
    return len(digits)


EFF_REL_TOL = 1e-12


def effective_digits(v: float) -> int:
    """Smallest d such that rounding v to d significant digits moves it by
    <= 1e-12 relative. A float64 repr such as 3.3400000000000004e-05 (binary
    arithmetic noise on a 3-digit value) therefore counts as 3 digits, while a
    genuine 4+ digit reading (relative step >= 1e-4) does not."""
    for d in range(1, 18):
        if abs(float(f"{v:.{d - 1}e}") - v) <= EFF_REL_TOL * abs(v):
            return d
    return 17


def measurement_rows(text: str):
    """Yield (header, row_cells) of the measurements block."""
    lines = text.replace("\r\n", "\n").split("\n")
    i, n = 0, len(lines)
    while i < n:
        line = lines[i]
        if line.startswith("tab") and "\t" in line:
            table = line.split("\t")[-1].strip()
            if i + 1 >= n:
                return
            header = [h.strip() for h in lines[i + 1].split("\t")]
            j = i + 2
            while j < n and not lines[j].startswith(">>>>>>>>>>"):
                if table == "measurements" and lines[j].strip():
                    yield header, lines[j].split("\t")
                j += 1
            i = j + 1
        else:
            i += 1


def select(text: str) -> dict:
    st = {"measurement_rows": 0, "has_magn_moment_column": False, "remanence_rows": 0,
          "empty_magn_moment": 0, "nonpositive_or_nonfinite": 0, "over_precision": 0,
          "nonremanence_rows": 0, "duplicate_rows": 0, "implausible_over_bound": 0}
    raw: list[tuple[float, int]] = []
    seen_rows: set = set()
    for header, cells in measurement_rows(text):
        st["measurement_rows"] += 1
        key = (tuple(header), tuple(cells[k].strip() if k < len(cells) else "" for k in range(len(header))))
        if key in seen_rows:
            st["duplicate_rows"] += 1
            continue
        seen_rows.add(key)
        try:
            ci = header.index("magn_moment")
        except ValueError:
            continue
        st["has_magn_moment_column"] = True
        mi = header.index("method_codes") if "method_codes" in header else None
        codes = [c.strip() for c in cells[mi].split(":")] if mi is not None and mi < len(cells) else []
        if not is_remanence_codes(codes):
            st["nonremanence_rows"] += 1
            continue
        st["remanence_rows"] += 1
        tok = cells[ci].strip() if ci < len(cells) else ""
        if not tok:
            st["empty_magn_moment"] += 1
            continue
        try:
            v = float(tok)
        except ValueError:
            v = float("nan")
        raw.append((v, effective_digits(v) if math.isfinite(v) and v > 0 else 99, sig_digits(tok)))
    st["nonempty_remanence_values"] = len(raw)
    pos = [(v, s, ps) for v, s, ps in raw if math.isfinite(v) and v > 0]
    st["nonpositive_or_nonfinite"] = len(raw) - len(pos)
    good = [(v, s, ps) for v, s, ps in pos if v <= MAX_PLAUSIBLE_AM2]
    st["implausible_over_bound"] = len(pos) - len(good)
    reason = ""
    if not st["has_magn_moment_column"]:
        reason = "no_magn_moment_column"
    elif len(raw) < MIN_VALUES:
        reason = "below_min_values_before_filters"
    elif len(raw) - len(good) > MAX_NONPOS_FRACTION * len(raw):
        reason = "signed_or_nonfinite_values"
    low = [v for v, s, ps in good if s <= MAX_SIG_DIGITS]
    st["over_precision"] = len(good) - len(low)
    st["float_noise_reprs"] = sum(1 for v, s, ps in good if s <= MAX_SIG_DIGITS < ps)
    if not reason and len(low) < MIN_LOWPREC_FRACTION * len(good):
        reason = "precision_regime_above_3_significant_digits"
    values = [struct.unpack("<f", struct.pack("<f", v))[0] for v in low]
    if not reason and len(values) < MIN_VALUES:
        reason = "below_min_values"
    if not reason:
        srt = sorted(values)
        med = srt[len(srt) // 2]
        st["median"] = med
        if not (MEDIAN_RANGE[0] <= med <= MEDIAN_RANGE[1]):
            reason = "median_outside_unit_sanity_range"
    st["kept_values"] = len(values) if not reason else 0
    return {"stats": st, "reason": reason, "values": values}


def load_plan(path: Path) -> list[dict]:
    rows = []
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def load_sources(path: Path) -> dict[str, dict]:
    with open(path, encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        return {r["contribution_id"]: r for r in (dict(zip(header, l.rstrip("\n").split("\t"))) for l in fh if l.strip())}


def build(repo_root: Path, data_dir: str, sources_path: Path) -> int:
    base = repo_root / data_dir
    dl = base / "downloads" / DATASET_ID
    out_dir = base / "samples" / DATASET_ID / SERIES_ID
    idx_dir = base / "index" / DATASET_ID
    filt_dir = base / "filtered" / DATASET_ID
    sources = load_sources(sources_path)
    plan = load_plan(dl / "download_plan.tsv")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True)
    idx_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)

    # newest upload first so that exact duplicates keep the latest contribution
    plan.sort(key=lambda r: (sources[r["contribution_id"]]["timestamp"], int(r["contribution_id"])), reverse=True)
    seen: dict[str, str] = {}
    outcomes = []
    kept = []
    for n, p in enumerate(plan, 1):
        cid = p["contribution_id"]
        src = sources[cid]
        with zipfile.ZipFile(dl / "contributions" / f"{cid}.zip") as zf:
            data = zf.read(p["member"])
        if hashlib.sha256(data).hexdigest() != p["member_sha256"]:
            raise SystemExit(f"member sha256 mismatch for {cid}")
        res = select(data.decode("utf-8-sig", errors="replace"))
        st, reason = res["stats"], res["reason"]
        payload = b""
        if not reason:
            payload = struct.pack(f"<{len(res['values'])}f", *res["values"])
            h = hashlib.sha256(payload).hexdigest()
            if h in seen:
                reason = f"duplicate_of_{seen[h]}"
            else:
                seen[h] = cid
        outcomes.append({"contribution_id": int(cid), "reason": reason or "kept", **st})
        if not reason:
            kept.append((int(cid), src, p, st, res["values"], payload))
        if n % 200 == 0:
            print(f"processed={n}/{len(plan)} kept={len(kept)}", flush=True)

    # near-duplicate rejection: largest first (ties: newest upload first)
    def ngrams(payload: bytes) -> set:
        u = struct.unpack(f"<{len(payload) // 4}I", payload)
        return {u[i:i + NEAR_DUP_NGRAM] for i in range(len(u) - NEAR_DUP_NGRAM + 1)}
    by_cid = {o["contribution_id"]: o for o in outcomes}
    kept.sort(key=lambda k: (len(k[4]), k[1]["timestamp"], k[0]), reverse=True)
    union: set = set()
    kept_grams: list[tuple[int, set]] = []
    survivors = []
    for k in kept:
        g = ngrams(k[5])
        inter = len(g & union)
        frac = inter / len(g) if g else 0.0
        if g and frac >= NEAR_DUP_CONTAINMENT:
            best = max(kept_grams, key=lambda kg: (len(g & kg[1]), -kg[0]))[0]
            by_cid[k[0]]["reason"] = f"near_duplicate_of_{best}"
            by_cid[k[0]]["kept_values"] = 0
            print(f"near_duplicate cid={k[0]} containment={frac:.3f} best={best}", flush=True)
            continue
        by_cid[k[0]]["max_prior_containment"] = f"{frac:.4f}"
        union |= g
        kept_grams.append((k[0], g))
        survivors.append(k)
    kept = survivors
    kept.sort(key=lambda k: k[0])
    rows = []
    for cid, src, p, st, values, payload in kept:
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/magic_{cid:05d}.f32"
        (base / rel).write_bytes(payload)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 32, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(payload), "value_count": len(values),
            "min": min(values), "max": max(values),
            "sha256": hashlib.sha256(payload).hexdigest(),
            "contribution_id": cid, "contribution_version": src["version"],
            "reference": src["reference"], "doi": src["doi"], "license": "CC-BY-4.0",
            "source_member": p["member"], "source_member_sha256": p["member_sha256"],
            "measurement_rows": st["measurement_rows"], "remanence_rows": st["remanence_rows"],
            "empty_magn_moment": st["empty_magn_moment"],
            "dropped_nonpositive": st["nonpositive_or_nonfinite"],
            "dropped_over_plausible_bound": st["implausible_over_bound"],
            "duplicate_rows": st["duplicate_rows"],
            "dropped_over_precision": st["over_precision"],
            "float_noise_repr_values": st["float_noise_reprs"],
        })
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    outcomes.sort(key=lambda o: o["contribution_id"])
    keys = ["contribution_id", "reason", "measurement_rows", "duplicate_rows", "has_magn_moment_column",
            "remanence_rows", "nonremanence_rows", "empty_magn_moment", "nonempty_remanence_values",
            "nonpositive_or_nonfinite", "implausible_over_bound", "over_precision", "float_noise_reprs",
            "kept_values", "max_prior_containment"]
    with open(filt_dir / "selection.tsv", "w", encoding="utf-8") as fh:
        fh.write("\t".join(keys) + "\n")
        for o in outcomes:
            fh.write("\t".join(str(o.get(k, "")) for k in keys) + "\n")
    from collections import Counter
    reasons = Counter(o["reason"].split("_of_")[0] for o in outcomes)
    total_values = sum(r["value_count"] for r in rows)
    summary = {"contributions_processed": len(plan), "samples": len(rows), "values": total_values,
               "bytes": 4 * total_values, "outcomes": dict(reasons)}
    (filt_dir / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--sources", required=True)
    a = ap.parse_args()
    return build(Path(a.repo_root), a.data_dir, Path(a.sources))


if __name__ == "__main__":
    raise SystemExit(main())
