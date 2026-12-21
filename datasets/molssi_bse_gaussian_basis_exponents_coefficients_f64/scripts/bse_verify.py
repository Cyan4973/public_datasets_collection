#!/usr/bin/env python3
"""Independent verification for the BSE exponent / coefficient float64 recipe.

Re-derives the component selection from the pinned wheel with its own
resolution, decoding, superseded-element and near-duplicate code (sorted-merge
containment on exact and 4-significant-digit rounded values rather than the
builder's Counter intersection), then checks every sample byte for
byte, the sample index, the manifest totals, and degeneracy conditions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "molssi_bse_gaussian_basis_exponents_coefficients_f64"
WHEEL_SHA256 = "8d20ea9075fa100bff28f7562333c1fc75c9723215ba4d498e05e6fa8e1594a8"
WHEEL_BYTES = 40139376
ROOT = "basis_set_exchange/data/"
EXP = "bse_gto_exponents_f64"
COEF = "bse_gto_contraction_coefficients_f64"
MIN_VALUES = 1000
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
              "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
TOKEN = re.compile(r"^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][+-]?\d+)?$")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


def num(tok: str) -> float:
    tok = tok.strip()
    if not TOKEN.match(tok):
        fail(f"malformed token {tok!r}")
    x = float(tok.translate(str.maketrans("dD", "eE")))
    if math.isinf(x) or math.isnan(x):
        fail(f"non-finite token {tok!r}")
    return x


def contained_share(a_sorted: list[float], b_sorted: list[float]) -> int:
    """Multiset intersection size via a two-pointer merge."""
    i = j = hits = 0
    while i < len(a_sorted) and j < len(b_sorted):
        if a_sorted[i] == b_sorted[j]:
            hits += 1
            i += 1
            j += 1
        elif a_sorted[i] < b_sorted[j]:
            i += 1
        else:
            j += 1
    return hits


def rederive(wheel: Path):
    with zipfile.ZipFile(wheel) as zf:
        def js(name):
            return json.loads(zf.read(name))
        meta = js(ROOT + "METADATA.json")
        comps: set[str] = set()
        used: set[tuple[str, int]] = set()   # (component, Z) taken by a latest orbital set
        for info in meta.values():
            if info["role"] != "orbital":
                continue
            ver = info["versions"][info["latest_version"]]
            table = js(ROOT + ver["file_relpath"])
            for z, rel in table["elements"].items():
                for c in js(ROOT + rel)["elements"][z]["components"]:
                    comps.add(ROOT + c)
                    used.add((ROOT + c, int(z)))
        decoded = {}
        for c in sorted(comps):
            doc = js(c)
            if doc["molssi_bse_schema"]["schema_type"] != "component":
                fail(f"{c} is not a component")
            ex, co = [], []
            ref_ex = ref_co = 0
            for zk, el in doc["elements"].items():
                live = (c, int(zk)) in used
                for sh in el.get("electron_shells", []):
                    if not sh["function_type"].startswith("gto"):
                        fail(f"{c}: non-GTO shell {sh['function_type']}")
                    e = [num(t) for t in sh["exponents"]]
                    if any(v <= 0 for v in e):
                        fail(f"{c}: non-positive exponent")
                    ex += e
                    if live:
                        ref_ex += len(e)
                    for row in sh["coefficients"]:
                        if len(row) != len(e):
                            fail(f"{c}: ragged contraction row")
                        co += [num(t) for t in row]
                        if live:
                            ref_co += len(row)
            if ex:
                decoded[c] = {EXP: ex, COEF: co,
                              "live": {EXP: ref_ex / len(ex),
                                       COEF: ref_co / len(co) if co else 0.0}}
    return decoded


def choose(decoded, series):
    cands = []
    for c, d in decoded.items():
        v = d[series]
        n = len(v)
        if not d["live"][series] >= 0.5:
            continue
        if n < MIN_VALUES:
            continue
        distinct = len(set(v)) / n
        if series == EXP:
            if distinct < 0.5:
                continue
        else:
            ph = sum(1 for x in v if x == 0.0 or abs(x) == 1.0) / n
            if ph > 0.5 or distinct < 0.25:
                continue
        cands.append(c)
    cands.sort(key=lambda c: (-len(decoded[c][series]), c))
    kept, kept_sorted, kept_round, hgbs = [], [], [], 0
    for c in cands:
        s = sorted(decoded[c][series])
        if any(contained_share(s, k) >= 0.9 * len(s) for k in kept_sorted):
            continue
        r = sorted(float(f"{x:.3e}") for x in s if x != 0.0 and abs(x) != 1.0)
        if any(contained_share(r, k) >= 0.8 * len(r) for k in kept_round):
            continue
        if c[len(ROOT):].startswith("lehtola_hgbs/"):
            if hgbs >= 1:
                continue
            hgbs += 1
        kept.append(c)
        kept_sorted.append(s)
        kept_round.append(r)
    # subset pass: smallest non-placeholder count first, against still-kept
    alive = dict(zip(kept, kept_round))
    for c in sorted(kept, key=lambda c: (len(alive[c]), c)):
        mine = alive[c]
        if any(o != c and contained_share(mine, alive[o]) >= 0.8 * len(mine) for o in list(alive)):
            del alive[c]
    kept = list(alive)
    return set(kept)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wheel", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    data_root = Path(a.data_root)
    wheel = Path(a.wheel)
    if wheel.stat().st_size != WHEEL_BYTES:
        fail("wheel size mismatch")
    h = hashlib.sha256(wheel.read_bytes()).hexdigest()
    if h != WHEEL_SHA256:
        fail("wheel sha256 mismatch")

    decoded = rederive(wheel)
    expected = {EXP: choose(decoded, EXP), COEF: choose(decoded, COEF)}

    rows = [json.loads(line) for line in Path(a.index).read_text().splitlines() if line.strip()]
    seen = {EXP: set(), COEF: set()}
    totals = {EXP: [0, 0], COEF: [0, 0]}
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}")
        s = r["series_id"]
        if s not in seen:
            fail(f"unknown series {s}")
        if r["dataset_id"] != DATASET_ID or r["numeric_kind"] != "float" or r["bit_width"] != 64 \
                or r["endianness"] != "little" or r["element_size_bytes"] != 8:
            fail(f"bad type fields in {r['sample_path']}")
        src = r["source_member"]
        if src in seen[s]:
            fail(f"duplicate sample for {src}")
        seen[s].add(src)
        if src not in decoded:
            fail(f"{src} not a derivable component")
        want = decoded[src][s]
        payload = (data_root / r["sample_path"]).read_bytes()
        n = len(want)
        if r["value_count"] != n or r["sample_size_bytes"] != 8 * n or len(payload) != 8 * n:
            fail(f"size mismatch {r['sample_path']}")
        if payload != struct.pack(f"<{n}d", *want):
            fail(f"byte mismatch {r['sample_path']}")
        if hashlib.sha256(payload).hexdigest() != r["sample_sha256"]:
            fail(f"sha256 mismatch {r['sample_path']}")
        if r["min_value"] != min(want) or r["max_value"] != max(want):
            fail(f"min/max mismatch {r['sample_path']}")
        if n < MIN_VALUES:
            fail(f"sample below {MIN_VALUES} values {r['sample_path']}")
        if len(set(want)) < 2:
            fail(f"constant sample {r['sample_path']}")
        if s == EXP and min(want) <= 0:
            fail("non-positive exponent stored")
        totals[s][0] += 1
        totals[s][1] += 8 * n

    for s in (EXP, COEF):
        if seen[s] != expected[s]:
            missing = sorted(expected[s] - seen[s])[:5]
            extra = sorted(seen[s] - expected[s])[:5]
            fail(f"{s}: selection mismatch missing={missing} extra={extra}")
        if len(seen[s]) < 5:
            fail(f"{s}: too few samples")

    manifest = tomllib.loads(Path(a.manifest).read_text())
    for ser in manifest["series"]:
        sid = ser["id"]
        if sid not in totals:
            fail(f"manifest series {sid} not produced")
        if ser["sample_count"] != totals[sid][0] or ser["total_size_bytes"] != totals[sid][1]:
            fail(f"manifest totals for {sid} {ser['sample_count']}/{ser['total_size_bytes']} "
                 f"!= realized {totals[sid][0]}/{totals[sid][1]}")
    print(json.dumps({"verify": "ok",
                      "series": {k: {"samples": v[0], "bytes": v[1]} for k, v in totals.items()}},
                     sort_keys=True))


if __name__ == "__main__":
    main()
