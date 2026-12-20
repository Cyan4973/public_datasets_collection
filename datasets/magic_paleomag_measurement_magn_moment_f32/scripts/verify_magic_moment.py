#!/usr/bin/env python3
"""Independent re-derivation and check of the magn_moment float32 samples.

Re-parses every validated contribution with a separate implementation (csv
reader over the measurements block, Decimal-based effective significant-digit count),
re-applies the selection policy documented in the manifest, and compares the
result byte-for-byte (sha256) with the emitted samples and the index. Also
rejects constant/degenerate samples and checks manifest totals and floors.
"""
from __future__ import annotations

import argparse
import csv
import decimal
import hashlib
import io
import json
import math
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "magic_paleomag_measurement_magn_moment_f32"
SERIES_ID = "magn_moment"
LT_ZERO_FIELD = {"LT-NO", "LT-AF-Z", "LT-T-Z", "LT-LT-Z", "LT-M-Z"}


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def measurements_table(text: str) -> tuple[bool, list[tuple[tuple, dict]]]:
    """All rows of every measurements block, plus whether magn_moment exists."""
    has_col, out = False, []
    for block in text.split("\n>>>>>>>>>>"):
        body = block.lstrip("\n")
        first, _, rest = body.partition("\n")
        if not first.startswith("tab") or first.split("\t")[-1].strip() != "measurements":
            continue
        rows = list(csv.reader(io.StringIO(rest, newline=""), delimiter="\t", quoting=csv.QUOTE_NONE))
        if not rows:
            continue
        header = [h.strip() for h in rows[0]]
        has_col = has_col or "magn_moment" in header
        for r in rows[1:]:
            if not any(c.strip() for c in r):
                continue
            out.append((tuple(header), {h: (r[k] if k < len(r) else "") for k, h in enumerate(header)}))
    return has_col, out


def remanence(codes_field: str) -> bool:
    codes = [c.strip() for c in codes_field.split(":")]
    lps = [c for c in codes if c[:3] == "LP-"]
    if lps:
        for c in lps:
            fam = c.split("-")
            if not (c == "LP-NRM" or (len(fam) >= 2 and fam[1] in ("DIR", "PI"))):
                return False
        return True
    lts = [c for c in codes if c[:3] == "LT-"]
    if not lts:
        return False
    for c in lts:
        if not any(c == z or c.startswith(z + "-") for z in LT_ZERO_FIELD):
            return False
    return True


def effective_sig(token: str, rel_tol: decimal.Decimal) -> int:
    """Smallest d such that the exact decimal token rounded (half-even) to d
    significant digits lies within rel_tol * |token| of the token."""
    try:
        d = decimal.Decimal(token.strip())
    except decimal.InvalidOperation:
        return 99
    if not d.is_finite() or d == 0:
        return 99
    for n in range(1, 18):
        ctx = decimal.Context(prec=n, rounding=decimal.ROUND_HALF_EVEN)
        r = ctx.plus(d)
        if abs(r - d) <= rel_tol * abs(d):
            return n
    return 17


def derive(text: str, p: dict) -> tuple[str, list[float]]:
    has_col, rows = measurements_table(text)
    if not has_col:
        return "no_column", []
    toks = []
    distinct_rows = set()
    for hdr, r in rows:
        if p["dedup_rows"]:
            sig = (hdr, tuple(r[h].strip() for h in hdr))
            if sig in distinct_rows:
                continue
            distinct_rows.add(sig)
        if not remanence(r.get("method_codes", "")):
            continue
        tok = r.get("magn_moment", "").strip()
        if tok:
            toks.append(tok)
    if len(toks) < p["min_values"]:
        return "few", []
    pos = []
    for t in toks:
        try:
            v = float(t)
        except ValueError:
            continue
        if math.isfinite(v) and 0 < v <= p["max_am2"]:
            pos.append(t)
    if (len(toks) - len(pos)) > p["max_nonpos"] * len(toks):
        return "signed", []
    low = [t for t in pos if effective_sig(t, p["rel_tol"]) <= p["max_sig"]]
    if len(low) < p["min_lowprec"] * len(pos):
        return "precision", []
    vals = list(struct.unpack(f"<{len(low)}f", struct.pack(f"<{len(low)}f", *[float(t) for t in low])))
    if len(vals) < p["min_values"]:
        return "few", []
    med = sorted(vals)[len(vals) // 2]
    if not (p["median_lo"] <= med <= p["median_hi"]):
        return "median", []
    return "kept", vals


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    base = Path(a.repo_root) / a.data_dir
    recipe = Path(a.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest must declare exactly one magn_moment series")
    series = series[0]
    pol = manifest["processing"]["selection_parameters"]
    params = {"min_values": int(pol["min_values"]), "max_nonpos": float(pol["max_nonpositive_fraction"]),
              "max_sig": int(pol["max_significant_digits"]), "min_lowprec": float(pol["min_low_precision_fraction"]),
              "median_lo": float(pol["median_min_am2"]),
              "rel_tol": decimal.Decimal(str(pol["effective_digits_relative_tolerance"])), "median_hi": float(pol["median_max_am2"]),
              "dedup_rows": bool(pol["drop_identical_duplicate_rows"]), "max_am2": float(pol["max_plausible_am2"]),
              "ngram": int(pol["near_duplicate_ngram"]), "containment": float(pol["near_duplicate_containment"])}

    dl = base / "downloads" / DATASET_ID
    with open(dl / "download_plan.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        plan = [dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    with open(recipe / "sources.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        sources = {r["contribution_id"]: r for r in (dict(zip(hdr, l.rstrip("\n").split("\t"))) for l in fh if l.strip())}
    for p in plan:
        if p["contribution_id"] not in sources:
            fail(f"download plan contains unpinned contribution {p['contribution_id']}")

    candidates: dict[int, bytes] = {}
    order = sorted(plan, key=lambda r: (sources[r["contribution_id"]]["timestamp"], int(r["contribution_id"])), reverse=True)
    seen = set()
    for p in order:
        cid = p["contribution_id"]
        with zipfile.ZipFile(dl / "contributions" / f"{cid}.zip") as zf:
            data = zf.read(f"{cid}/magic_contribution_{cid}.txt")
        if hashlib.sha256(data).hexdigest() != p["member_sha256"]:
            fail(f"source member hash changed for {cid}")
        status, vals = derive(data.decode("utf-8-sig", errors="replace").replace("\r\n", "\n"), params)
        if status != "kept":
            continue
        payload = struct.pack(f"<{len(vals)}f", *vals)
        h = hashlib.sha256(payload).hexdigest()
        if h in seen:
            continue
        seen.add(h)
        candidates[int(cid)] = payload

    # near-duplicate containment over byte windows of ngram consecutive float32 values
    w = 4 * params["ngram"]
    def windows(blob: bytes) -> set:
        return {blob[i:i + w] for i in range(0, len(blob) - w + 1, 4)}
    # descending kept size, ties: newest timestamp (then higher id) first
    rank = sorted(candidates, key=lambda c: (len(candidates[c]), sources[str(c)]["timestamp"], c), reverse=True)
    pool: set = set()
    expected: dict[int, bytes] = {}
    for c in rank:
        g = windows(candidates[c])
        if g and len(g & pool) >= params["containment"] * len(g):
            continue
        pool.update(g)
        expected[c] = candidates[c]

    rows = [json.loads(l) for l in open(base / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8") if l.strip()]
    got = {int(r["contribution_id"]): r for r in rows}
    if len(got) != len(rows):
        fail("duplicate contribution in index")
    if set(got) != set(expected):
        fail(f"index/derivation contribution sets differ: only_index={sorted(set(got)-set(expected))[:10]} "
             f"only_derived={sorted(set(expected)-set(got))[:10]}")
    total_bytes = 0
    counts = []
    hashes = set()
    for cid, r in sorted(got.items()):
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4), ("float_format", "ieee754")):
            if r.get(k) != v:
                fail(f"{cid}: index field {k}={r.get(k)!r}")
        f = base / r["sample_path"]
        blob = f.read_bytes()
        if r.get("duplicate_rows") is None or r.get("dropped_over_plausible_bound") is None:
            fail(f"{cid}: index lacks duplicate_rows / dropped_over_plausible_bound")
        if blob != expected[cid]:
            fail(f"{cid}: sample bytes differ from independent derivation")
        n = len(blob) // 4
        if len(blob) != r["sample_size_bytes"] or n != r["value_count"]:
            fail(f"{cid}: size/value_count mismatch")
        vals = struct.unpack(f"<{n}f", blob)
        if min(vals) != r["min"] or max(vals) != r["max"]:
            fail(f"{cid}: index min/max differ from stored float32 values")
        if not all(math.isfinite(v) and v > 0 for v in vals):
            fail(f"{cid}: non-finite or non-positive value")
        distinct = len(set(vals))
        if distinct < 50 or min(vals) == max(vals):
            fail(f"{cid}: degenerate sample ({distinct} distinct values)")
        h = hashlib.sha256(blob).hexdigest()
        if h != r["sha256"] or h in hashes:
            fail(f"{cid}: sha256 mismatch or duplicate sample")
        hashes.add(h)
        total_bytes += len(blob)
        counts.append(n)
    if series["sample_count"] != len(rows) or series["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series['sample_count']}/{series['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    counts.sort()
    median = counts[len(counts) // 2]
    if sum(counts) < 10000 or median < 1000:
        fail(f"floor not met: values={sum(counts)} median={median}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    print(f"verify ok samples={len(rows)} values={sum(counts)} bytes={total_bytes} median_values={median} "
          f"min_values={counts[0]} max_values={counts[-1]} contributions_checked={len(plan)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
