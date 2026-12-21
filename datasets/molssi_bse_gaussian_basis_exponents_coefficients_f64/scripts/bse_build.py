#!/usr/bin/env python3
"""Build Gaussian basis-set exponent / contraction-coefficient float64 samples.

Reads only the locally downloaded, pinned basis_set_exchange-0.12 wheel (a zip)
and emits one raw little-endian float64 sample per retained BSE *component*
data file, for two separate homogeneous series:

  bse_gto_exponents_f64     primitive Gaussian exponents (bohr^-2)
  bse_gto_contraction_coefficients_f64   contraction coefficients

Pure standard library.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import statistics
import struct
import sys
import zipfile
from pathlib import Path

DATASET_ID = "molssi_bse_gaussian_basis_exponents_coefficients_f64"
WHEEL_NAME = "basis_set_exchange-0.12-py3-none-any.whl"
WHEEL_SHA256 = "8d20ea9075fa100bff28f7562333c1fc75c9723215ba4d498e05e6fa8e1594a8"
WHEEL_BYTES = 40139376
DATA_PREFIX = "basis_set_exchange/data/"

EXP_SERIES = "bse_gto_exponents_f64"
COEF_SERIES = "bse_gto_contraction_coefficients_f64"

# Selection policy (documented in manifest.toml / README.md; verify.sh
# re-implements it independently).
MIN_VALUES = 1000              # per-series values in one component sample
EXP_MIN_DISTINCT_SHARE = 0.50  # drop universal / per-element-replicated exponent sets
COEF_MAX_PLACEHOLDER_SHARE = 0.50  # exact 0.0 / +-1.0 share (uncontracted / block zeros)
COEF_MIN_DISTINCT_SHARE = 0.25     # drop STO-nG-style replicated universal contractions
CONTAINMENT = 0.90             # near-duplicate: >=90% of multiset inside one kept component
ROUNDED_CONTAINMENT = 0.80     # near-duplicate after rounding non-placeholders to 4 sig. digits
MIN_REFERENCED_SHARE = 0.50    # superseded component: <50% of values on referenced elements
FAMILY_CAP = {"lehtola_hgbs": 1}   # one programmatic generator must not dominate
PLACEHOLDERS = (0.0, 1.0, -1.0)
ALLOWED_FUNCTION_TYPES = {"gto", "gto_spherical", "gto_cartesian"}
DECIMAL_RE = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)([eEdD][+-]?\d+)?$")


def parse_decimal(token: str) -> float:
    if not isinstance(token, str):
        raise ValueError(f"non-string numeric token {token!r}")
    t = token.strip()
    if not DECIMAL_RE.match(t):
        raise ValueError(f"malformed decimal token {token!r}")
    value = float(t.replace("D", "E").replace("d", "e"))
    if not math.isfinite(value):
        raise ValueError(f"non-finite token {token!r}")
    return value


def significant_digits(token: str) -> int:
    mant = re.split(r"[eEdD]", token.strip())[0].lstrip("+-").replace(".", "")
    mant = mant.lstrip("0").rstrip("0")
    return len(mant)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(zf: zipfile.ZipFile, name: str):
    return json.loads(zf.read(name).decode("utf-8"))


def resolve_orbital_components(zf: zipfile.ZipFile):
    """Map component path -> sorted list of orbital basis-set names (latest version).

    Also returns component path -> set of atomic numbers (as source string keys)
    that at least one latest-version orbital basis set takes from the component.
    """
    meta = load_json(zf, DATA_PREFIX + "METADATA.json")
    refs: dict[str, set[str]] = collections.defaultdict(set)
    ref_z: dict[str, set[str]] = collections.defaultdict(set)
    n_sets = 0
    for name, info in sorted(meta.items()):
        if info.get("role") != "orbital":
            continue
        n_sets += 1
        latest = info["latest_version"]
        table_name = DATA_PREFIX + info["versions"][latest]["file_relpath"]
        table = load_json(zf, table_name)
        if table["molssi_bse_schema"]["schema_type"] != "table":
            raise ValueError(f"{table_name}: not a table file")
        for z, element_rel in table["elements"].items():
            element_file = load_json(zf, DATA_PREFIX + element_rel)
            if element_file["molssi_bse_schema"]["schema_type"] != "element":
                raise ValueError(f"{element_rel}: not an element file")
            for comp in element_file["elements"][z]["components"]:
                refs[DATA_PREFIX + comp].add(name)
                ref_z[DATA_PREFIX + comp].add(z)
    return {k: sorted(v) for k, v in refs.items()}, dict(ref_z), n_sets


def decode_component(zf: zipfile.ZipFile, name: str):
    doc = load_json(zf, name)
    if doc["molssi_bse_schema"]["schema_type"] != "component":
        raise ValueError(f"{name}: schema_type is not component")
    exps: list[float] = []
    exp_sig: list[int] = []
    coefs: list[float] = []
    per_z: dict[str, list[int]] = {}   # Z -> [exponent count, coefficient count]
    n_elements = n_shells = 0
    for z, element in doc["elements"].items():  # stored order
        n_ex0, n_co0 = len(exps), len(coefs)
        shells = element.get("electron_shells") or []
        if shells:
            n_elements += 1
        for shell in shells:
            ftype = shell["function_type"]
            if ftype not in ALLOWED_FUNCTION_TYPES:
                raise ValueError(f"{name} Z={z}: unexpected function_type {ftype!r}")
            n_shells += 1
            ex_tokens = shell["exponents"]
            for tok in ex_tokens:
                v = parse_decimal(tok)
                if not v > 0.0:
                    raise ValueError(f"{name} Z={z}: non-positive exponent {tok!r}")
                exps.append(v)
                exp_sig.append(significant_digits(tok))
            for row in shell["coefficients"]:
                if len(row) != len(ex_tokens):
                    raise ValueError(f"{name} Z={z}: coefficient row length != exponent count")
                for tok in row:
                    coefs.append(parse_decimal(tok))
        per_z[z] = [len(exps) - n_ex0, len(coefs) - n_co0]
    return {
        "per_z": per_z,
        "exponents": exps,
        "exp_sig": exp_sig,
        "coefficients": coefs,
        "n_elements": n_elements,
        "n_shells": n_shells,
    }


def family_of(path: str) -> str:
    return path[len(DATA_PREFIX):].split("/")[0]


def sample_stem(path: str) -> str:
    rel = path[len(DATA_PREFIX):]
    if rel.endswith(".json"):
        rel = rel[:-5]
    return re.sub(r"[^A-Za-z0-9._+-]", "_", rel.replace("/", "__"))


def eligible(series: str, values: list[float]) -> tuple[bool, str]:
    n = len(values)
    if n < MIN_VALUES:
        return False, "below_min_values"
    distinct = len(set(values)) / n
    if series == EXP_SERIES:
        if distinct < EXP_MIN_DISTINCT_SHARE:
            return False, "replicated_exponent_set"
    else:
        placeholder = sum(1 for v in values if v in PLACEHOLDERS) / n
        if placeholder > COEF_MAX_PLACEHOLDER_SHARE:
            return False, "placeholder_dominated"
        if distinct < COEF_MIN_DISTINCT_SHARE:
            return False, "replicated_contraction_set"
    return True, ""


def referenced_share(d: dict, zs: set[str], key: str) -> float:
    col = 0 if key == "exponents" else 1
    total = sum(c[col] for c in d["per_z"].values())
    used = sum(c[col] for z, c in d["per_z"].items() if z in zs)
    return used / total if total else 0.0


def rounded_nonplaceholder(values: list[float]) -> collections.Counter:
    return collections.Counter(float("%.3e" % v) for v in values if v not in PLACEHOLDERS)


def select(series: str, decoded: dict[str, dict], key: str, ref_z: dict[str, set[str]]):
    reasons: dict[str, str] = {}
    candidates = []
    for path, d in decoded.items():
        if referenced_share(d, ref_z[path], key) < MIN_REFERENCED_SHARE:
            reasons[path] = "superseded_component"
            continue
        ok, why = eligible(series, d[key])
        if ok:
            candidates.append(path)
        else:
            reasons[path] = why
    candidates.sort(key=lambda p: (-len(decoded[p][key]), p))
    kept: list[str] = []
    kept_counters: list[collections.Counter] = []
    kept_rounded: list[collections.Counter] = []
    fam_count: collections.Counter = collections.Counter()
    for path in candidates:
        values = decoded[path][key]
        counter = collections.Counter(values)
        dup_of = None
        for kp, kc in zip(kept, kept_counters):
            if sum((counter & kc).values()) >= CONTAINMENT * len(values):
                dup_of = kp
                break
        if dup_of is not None:
            reasons[path] = "near_duplicate_of:" + dup_of[len(DATA_PREFIX):]
            continue
        rounded = rounded_nonplaceholder(values)
        n_np = sum(rounded.values())
        for kp, kr in zip(kept, kept_rounded):
            if sum((rounded & kr).values()) >= ROUNDED_CONTAINMENT * n_np:
                dup_of = kp
                break
        if dup_of is not None:
            reasons[path] = "near_duplicate_rounded_of:" + dup_of[len(DATA_PREFIX):]
            continue
        fam = family_of(path)
        if fam in FAMILY_CAP and fam_count[fam] >= FAMILY_CAP[fam]:
            reasons[path] = "family_cap"
            continue
        kept.append(path)
        kept_counters.append(counter)
        kept_rounded.append(rounded)
        fam_count[fam] += 1
    # Subset pass: the forward rule is directional (candidate vs kept), so a
    # kept component whose rounded non-placeholder multiset sits >=80% inside a
    # later-kept one survives when it had more total values (e.g. extra exact
    # 0.0 blocks). Visit kept components by ascending non-placeholder count,
    # then path, and drop such subsets against the still-kept set.
    rmap = dict(zip(kept, kept_rounded))
    alive = set(kept)
    for path in sorted(kept, key=lambda p: (sum(rmap[p].values()), p)):
        n_np = sum(rmap[path].values())
        for other in sorted(alive):
            if other != path and sum((rmap[path] & rmap[other]).values()) >= ROUNDED_CONTAINMENT * n_np:
                reasons[path] = "near_duplicate_rounded_subset_of:" + other[len(DATA_PREFIX):]
                alive.discard(path)
                break
    kept = [p for p in kept if p in alive]
    return kept, reasons


def stored_minmax(payload: bytes, n: int) -> tuple[float, float]:
    vals = struct.unpack(f"<{n}d", payload)
    return min(vals), max(vals)


def cmd_build(args) -> None:
    data_root = Path(args.data_root).resolve()
    wheel = Path(args.wheel)
    if wheel.stat().st_size != WHEEL_BYTES or sha256_file(wheel) != WHEEL_SHA256:
        raise SystemExit("wheel size/sha256 mismatch; rerun download.sh")
    samples_root = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for p in (index_path.parent, stats_path.parent):
        p.mkdir(parents=True, exist_ok=True)

    with zipfile.ZipFile(wheel) as zf:
        bad = zf.testzip()
        if bad is not None:
            raise SystemExit(f"corrupt zip member {bad}")
        refs, ref_z, n_sets = resolve_orbital_components(zf)
        decoded = {p: decode_component(zf, p) for p in sorted(refs)}

    with_shells = {p: d for p, d in decoded.items() if d["exponents"]}
    plan = {
        EXP_SERIES: select(EXP_SERIES, with_shells, "exponents", ref_z),
        COEF_SERIES: select(COEF_SERIES, with_shells, "coefficients", ref_z),
    }

    rows = []
    summary: dict[str, dict] = {}
    for series, (kept, reasons) in plan.items():
        key = "exponents" if series == EXP_SERIES else "coefficients"
        out_dir = samples_root / series
        out_dir.mkdir(parents=True, exist_ok=True)
        for old in out_dir.glob("*.f64"):
            old.unlink()
        agg = hashlib.sha256()
        fam_values: collections.Counter = collections.Counter()
        sig_hist: collections.Counter = collections.Counter()
        placeholder_total = 0
        counts = []
        stems = set()
        holders: collections.Counter = collections.Counter()  # value -> #kept samples containing it
        for path in kept:
            holders.update({v for v in decoded[path][key] if v not in PLACEHOLDERS})
        np_total = np_repeat = 0
        for path in sorted(kept):
            d = decoded[path]
            values = d[key]
            n = len(values)
            payload = struct.pack(f"<{n}d", *values)
            stem = sample_stem(path)
            if stem in stems:
                raise SystemExit(f"sample name collision {stem}")
            stems.add(stem)
            out = out_dir / f"{stem}.f64"
            tmp = out.with_suffix(".f64.tmp")
            tmp.write_bytes(payload)
            tmp.replace(out)
            agg.update(payload)
            lo, hi = stored_minmax(payload, n)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": series,
                "sample_path": str(out.resolve().relative_to(data_root)),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "min_value": lo,
                "max_value": hi,
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
                "source_member": path,
                "bse_family": family_of(path),
                "orbital_basis_sets": refs[path],
                "element_count": d["n_elements"],
                "shell_count": d["n_shells"],
                "distinct_value_share": round(len(set(values)) / n, 6),
            }
            if series == EXP_SERIES:
                gt7 = sum(1 for s in d["exp_sig"] if s > 7)
                row["exponent_share_gt7_significant_digits"] = round(gt7 / n, 6)
                sig_hist.update(d["exp_sig"])
            else:
                ph = sum(1 for v in values if v in PLACEHOLDERS)
                row["placeholder_share"] = round(ph / n, 6)
                placeholder_total += ph
            np_vals = [v for v in values if v not in PLACEHOLDERS]
            np_total += len(np_vals)
            np_repeat += sum(1 for v in np_vals if holders[v] >= 2)
            row["referenced_value_share"] = round(referenced_share(d, ref_z[path], key), 6)
            rows.append(row)
            fam_values[family_of(path)] += n
            counts.append(n)
        total = sum(counts)
        s = {
            "sample_count": len(counts),
            "total_values": total,
            "total_size_bytes": total * 8,
            "min_sample_values": min(counts),
            "median_sample_values": statistics.median(counts),
            "max_sample_values": max(counts),
            "aggregate_sha256": agg.hexdigest(),
            "family_count": len(fam_values),
            "cross_sample_exact_repeat_share": round(np_repeat / np_total, 4),
            "family_value_share": {f: round(v / total, 4) for f, v in fam_values.most_common()},
            "skip_reasons": dict(collections.Counter(r.split(":")[0] for r in reasons.values())),
            "skipped": {p[len(DATA_PREFIX):]: r for p, r in sorted(reasons.items())},
        }
        if series == EXP_SERIES:
            s["significant_digit_histogram"] = {str(k): v for k, v in sorted(sig_hist.items())}
            s["share_gt7_significant_digits"] = round(
                sum(v for k, v in sig_hist.items() if k > 7) / total, 4)
        else:
            s["placeholder_share"] = round(placeholder_total / total, 4)
        summary[series] = s

    rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    tmp_index = index_path.with_suffix(".jsonl.tmp")
    with tmp_index.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True, separators=(",", ":")) + "\n")
    tmp_index.replace(index_path)

    stats = {
        "dataset_id": DATASET_ID,
        "source": {"wheel": WHEEL_NAME, "sha256": WHEEL_SHA256, "bytes": WHEEL_BYTES},
        "orbital_basis_sets": n_sets,
        "orbital_components_referenced": len(refs),
        "orbital_components_with_electron_shells": len(with_shells),
        "policy": {
            "min_values": MIN_VALUES,
            "exp_min_distinct_share": EXP_MIN_DISTINCT_SHARE,
            "coef_max_placeholder_share": COEF_MAX_PLACEHOLDER_SHARE,
            "coef_min_distinct_share": COEF_MIN_DISTINCT_SHARE,
            "containment": CONTAINMENT,
            "rounded_containment_4sig": ROUNDED_CONTAINMENT,
            "min_referenced_value_share": MIN_REFERENCED_SHARE,
            "family_cap": FAMILY_CAP,
        },
        "series": summary,
    }
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    brief = {k: {kk: vv for kk, vv in v.items() if kk != "skipped"} for k, v in summary.items()}
    print(json.dumps({"orbital_basis_sets": n_sets,
                      "orbital_components_referenced": len(refs),
                      "series": brief}, indent=2, sort_keys=True))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--wheel", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--data-root", required=True)
    cmd_build(ap.parse_args())


if __name__ == "__main__":
    main()
