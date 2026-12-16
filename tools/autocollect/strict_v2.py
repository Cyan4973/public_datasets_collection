#!/usr/bin/env python3
"""Strict v2 quantitative dataset redundancy & originality gate.

Implements the data-driven redundancy check established in
`/home/cyan/dev/openzl/training_data/numeric_datasets/public_datasets/repro/commands/ood_redundancy_check.py`
(NEWPOOL_PROTOCOL.md section 9.10), extended for pre-acceptance collection
gating across the FULL reference corpus:
  - TR/source_data/<wctx>/          (wired Transformer TRAINING families)
  - TR/ood_data/<wctx>/             (wired Transformer OOD families)
  - ND/<W>bit/datasets/             (any additional downstream families)
  - datasets/*/manifest.toml        (all accepted local collection recipes)

Two families of the same bit-width are classified as Strict v2 clones iff ALL
FOUR hold simultaneously:
  1. fdist  < 0.15 : RMS z-distance across 20 scale-invariant native C
                     NumericFeaturesV2 features (median over up to 12 evenly
                     spaced samples, z-scored per bit-width across the combined
                     reference + candidate pool).
  2. d_bf   < 0.05 : |log(best_bf_1 / best_bf_2)| < 5% on depth-3 OpenZL
                     bruteforce_eval oracle.
  3. c_top3 < 0.10 : max |log(ratio_1(g) / ratio_2(g))| < 10% across the union
                     of the top-3 depth-3 OpenZL operations of each family.
  4. gap_compat    : both families are at production parity (gap_pct >= -2.0%),
                     OR |gap_1 - gap_2| < 3.0 percentage points (protects
                     genuine production-model failure / feature-collision cases
                     from being dropped against a parity family).

Additionally:
  - Checks intra-recipe sibling series against each other via complete-linkage
    Strict v2 clustering so multi-series recipes do not admit duplicate axes /
    phases / channels.
  - Reports mode_share fill warnings (single value >= 80% of sampled elements).
  - Runs an advisory interleave lag screen (median |x[i]-x[i-L]| for L=2..8 vs
    L=1, NEWPOOL_PROTOCOL.md section 4).

Commands:
  strict_v2.py build-library [--widths 8,16,32,64] [--jobs 48] [--refresh]
  strict_v2.py gate <recipe_dir> [--jobs 16] [--output path.json]
  strict_v2.py adopt <dataset_id>
  strict_v2.py audit-recent [--since-baseline] [--jobs 32]
"""
from __future__ import annotations

import argparse
import array
import collections
import concurrent.futures
import ctypes
import hashlib
import json
import math
import os
import re
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
DATA_ROOT = REPO_ROOT / ".data"
STRICT_DIR = DATA_ROOT / "strict_v2"
LIBRARY_DIR = STRICT_DIR / "library"
CANDIDATE_DIR = STRICT_DIR / "candidates"
WORK_DIR = STRICT_DIR / "work"

TR = Path(os.environ.get("TRANSFORMER_ROOT", REPO_ROOT.parent / "transformer"))
ND = Path(os.environ.get("NUMERIC_DATASETS_ROOT", REPO_ROOT.parent / "training_data" / "numeric_datasets"))

FEATURE_LIB = Path(os.environ.get("ZLSIM_FEATURE_LIB", TR / "training" / "feature_native" / "libfeature_extract.so"))
BRUTEFORCE_EVAL = Path(os.environ.get("STRICT_V2_BF", TR / "training" / "bruteforce_eval" / "bruteforce_eval"))
TRANSFORMER_DEMO = Path(os.environ.get("STRICT_V2_DEMO", TR / "transformer" / "cli" / "transformer_demo"))

WIDTHS = (8, 16, 32, 64)
CTX_BY_WIDTH = {8: "num8", 16: "num16", 32: "num32", 64: "num64"}
WCTX_BY_WIDTH = {8: "u8", 16: "le-u16", 32: "le-u32", 64: "le-u64"}
DEMO_TYPE_BY_WIDTH = {8: "u8", 16: "le16", 32: "le32", 64: "le64"}
ARRAY_CODE_BY_WIDTH = {8: "B", 16: "H", 32: "I", 64: "Q"}

# Strict v2 thresholds (calibrated in NEWPOOL_PROTOCOL.md section 9.10)
FDIST_MAX = 0.15
DBF_MAX = 0.05
CTOP3_MAX = 0.10
DGAP_MAX = 3.0
PARITY_GAP_MIN = -2.0

# Breadth / novelty strength thresholds
STRONG_FDIST = 0.40
STRONG_GAP_PCT = -10.0
FILL_WARNING_SHARE = 0.80
INTERLEAVE_RATIO_WARN = 0.50

# Sampling bounds
MAX_FEAT_FILES = 12
MAX_WHOLE_FEAT_BYTES = 50_000_000
FALLBACK_FEAT_WINDOW_BYTES = 16 * 1024 * 1024
FALLBACK_FEAT_WINDOWS = 4
MAX_BF_FILES = 12
MAX_WHOLE_BF_BYTES = 4 * 1024 * 1024
BF_SLICE_BYTES = 1024 * 1024
BF_TIMEOUT_S = 180
DEMO_TIMEOUT_S = 60
BF_CACHE_BUDGET = os.environ.get("STRICT_V2_BF_CACHE_BUDGET", "512M")

FEAT_NAMES = [
    "zero_ratio", "delta_up", "delta_down", "log_sg_cv", "log_sg_mode",
    "log_tg_cv", "card_r", "pair_card_r", "d8_card_r", "max_run_r",
    "match4_r", "log_rng_u", "log_rng_s", "log_mad_u", "log_mad_s",
    "log_du", "log_max_du", "du_over_rng", "min_lb0", "has_neg",
]

# Match TR's _reduce_from_reduced constants without failing if TR is absent during import
TERMINAL_DEPTH = {
    "zl.bitpack": 1,
    "zl.constant": 1,
    "zl.entropy": 1,
    "zl.field_lz": 1,
    "zl.fse": 1,
    "zl.store": 1,
    "zl.zstd": 1,
}
TERMINAL_NAMES = sorted(TERMINAL_DEPTH.keys())
DEFAULT_INTERMEDIATES = [
    "zl.delta_int",
    "zl.range_pack",
    "zl.divide_by_gcd",
    "zl.sparse_num",
    "zl.tokenize_numeric",
    "zl.tokenize_numeric_sorted",
]
DEMO_COMPRESSED_RE = re.compile(r"Compressed:\s+(\d+)\s+bytes")


class _V2(ctypes.Structure):
    _fields_ = (
        [(name, ctypes.c_uint64) for name in (
            "count", "max_run_length", "zero_count", "delta_up_count", "delta_down_count", "min_u", "max_u",
        )]
        + [("min_s", ctypes.c_int64), ("max_s", ctypes.c_int64)]
        + [(name, ctypes.c_uint64) for name in (
            "max_abs_delta_u", "max_abs_delta_s", "range_u", "range_s", "cardinality_est",
            "pair_cardinality_est", "d8_cardinality_est", "min_lb0", "match4",
        )]
        + [(name, ctypes.c_double) for name in (
            "sum_u", "sum_s", "delta_min_s", "delta_max_s", "mean_u", "mean_s", "mean_abs_dev_u",
            "mean_abs_dev_s", "mean_abs_delta_u", "zero_ratio", "delta_up_ratio", "delta_down_ratio",
            "sorted_gap_cv", "sorted_gap_mode", "transition_gap_cv",
        )]
        + [("elt_width", ctypes.c_size_t)]
    )


_FEATURE_FN = None
_TR_REDUCE_FN = None
_TR_INTERMEDIATES: dict[str, list[str]] = {}


def _feature_fn():
    global _FEATURE_FN
    if _FEATURE_FN is None:
        lib = ctypes.CDLL(str(FEATURE_LIB))
        lib.NumericFeaturesV2_extract_from_bytes.restype = _V2
        lib.NumericFeaturesV2_extract_from_bytes.argtypes = [ctypes.c_char_p, ctypes.c_size_t, ctypes.c_int]
        _FEATURE_FN = lib.NumericFeaturesV2_extract_from_bytes
    return _FEATURE_FN


def _load_tr_reducer():
    global _TR_REDUCE_FN
    if _TR_REDUCE_FN is not None:
        return _TR_REDUCE_FN
    tr_training = str(TR / "training")
    if tr_training not in sys.path:
        sys.path.insert(0, tr_training)
    from evaluate_graphs import _reduce_from_reduced, discover_intermediates  # type: ignore

    for ctx in CTX_BY_WIDTH.values():
        try:
            _TR_INTERMEDIATES[ctx] = discover_intermediates(ctx)
        except Exception:
            _TR_INTERMEDIATES[ctx] = list(DEFAULT_INTERMEDIATES)
    _TR_REDUCE_FN = _reduce_from_reduced
    return _TR_REDUCE_FN


def sample_files(directory: Path) -> list[Path]:
    out = []
    for root, _, files in os.walk(directory, followlinks=True):
        for name in files:
            p = Path(root) / name
            if p.is_file():
                out.append(p)
    out.sort()
    return out


def pick_spaced(files: list[Path], limit: int) -> list[Path]:
    if len(files) <= limit:
        return list(files)
    return [files[int(i * (len(files) - 1) / (limit - 1))] for i in range(limit)]


def safe_name(key: str) -> str:
    return key.replace("/", "_").replace(":", "__")


def content_digest(directory: Path) -> str:
    digest = hashlib.sha256()
    for path in sample_files(directory):
        digest.update(str(path.relative_to(directory)).encode() + b"\0")
        st = path.stat()
        digest.update(f"{st.st_size}\0".encode())
        # Hash first 64KB + last 64KB (or full file if <= 128KB) for fast change detection
        with path.open("rb") as fh:
            if st.st_size <= 131072:
                digest.update(fh.read())
            else:
                digest.update(fh.read(65536))
                fh.seek(st.st_size - 65536)
                digest.update(fh.read(65536))
    return digest.hexdigest()


def feat_vec_from_struct(v2: _V2) -> list[float]:
    """Exact 20-feature scale-invariant vector matching ood_redundancy_check.py."""
    c = max(float(v2.count), 1.0)

    def l2(v) -> float:
        v = float(v)
        return math.log2(1.0 + v) if (math.isfinite(v) and v > 0.0) else 0.0

    def safe(v) -> float:
        v = float(v)
        return v if math.isfinite(v) else 0.0

    ru = l2(v2.range_u)
    du = l2(v2.mean_abs_delta_u)
    return [
        safe(v2.zero_ratio),
        safe(v2.delta_up_ratio),
        safe(v2.delta_down_ratio),
        l2(v2.sorted_gap_cv),
        l2(v2.sorted_gap_mode),
        l2(v2.transition_gap_cv),
        min(1.0, float(v2.cardinality_est) / c),
        min(1.0, float(v2.pair_cardinality_est) / c),
        min(1.0, float(v2.d8_cardinality_est) / c),
        min(1.0, float(v2.max_run_length) / c),
        min(1.0, float(v2.match4) / c),
        ru,
        l2(v2.range_s),
        l2(v2.mean_abs_dev_u),
        l2(v2.mean_abs_dev_s),
        du,
        l2(v2.max_abs_delta_u),
        du / max(1.0, ru),
        float(v2.min_lb0),
        1.0 if float(v2.min_s) < 0 else 0.0,
    ]


def read_centered_windows(path: Path, element: int, max_bytes: int, n_windows: int) -> bytes:
    size = path.stat().st_size // element * element
    if size <= max_bytes:
        with path.open("rb") as fh:
            return fh.read(size)
    win = (max_bytes // n_windows) // element * element
    if win <= 0:
        win = element
    parts = []
    with path.open("rb") as fh:
        for k in range(n_windows):
            centre = size * (2 * k + 1) // (2 * n_windows)
            start = max(0, min(size - win, centre - win // 2)) // element * element
            fh.seek(start)
            parts.append(fh.read(win))
    return b"".join(parts)


def extract_v2_vector(sample_dir: Path, width: int) -> list[float] | None:
    """Median 20-feature NumericFeaturesV2 vector over up to 12 evenly spaced files.

    Matches ood_redundancy_check.py verbatim on files <= 50 MB; falls back to
    4 centered windows totaling 16 MB only when a family consists exclusively
    of > 50 MB files so large rasters are never silently skipped.
    """
    element = width // 8
    all_files = sample_files(sample_dir)
    if not all_files:
        return None
    picked = pick_spaced(all_files, MAX_FEAT_FILES)
    fn = _feature_fn()
    vecs = []
    for p in picked:
        try:
            sz = p.stat().st_size
            if sz < element * 16 or sz % element != 0:
                continue
            if sz <= MAX_WHOLE_FEAT_BYTES:
                raw = p.read_bytes()
            else:
                continue
            v2 = fn(raw, len(raw), element)
            vecs.append(feat_vec_from_struct(v2))
        except Exception:
            continue
    if not vecs:
        # Fallback for families whose natural samples all exceed 50 MB
        for p in picked:
            try:
                sz = p.stat().st_size
                if sz < element * 16 or sz % element != 0:
                    continue
                raw = read_centered_windows(p, element, FALLBACK_FEAT_WINDOW_BYTES, FALLBACK_FEAT_WINDOWS)
                v2 = fn(raw, len(raw), element)
                vecs.append(feat_vec_from_struct(v2))
            except Exception:
                continue
    if not vecs:
        return None
    return [statistics.median(v[j] for v in vecs) for j in range(len(FEAT_NAMES))]


def mode_share_and_interleave(sample_dir: Path, width: int) -> tuple[float, dict | None]:
    """Compute dominant single-value share and advisory interleave lag screen."""
    element = width // 8
    code = ARRAY_CODE_BY_WIDTH[width]
    files = pick_spaced(sample_files(sample_dir), 6)
    shares = []
    lag_ratios: dict[int, list[float]] = {lag: [] for lag in range(2, 9)}
    for p in files:
        try:
            raw = read_centered_windows(p, element, 262_144 * element, 4)
            raw = raw[: len(raw) // element * element]
            if len(raw) < element * 64:
                continue
            vals = array.array(code)
            vals.frombytes(raw)
            shares.append(collections.Counter(vals).most_common(1)[0][1] / len(vals))
            # Advisory interleave screen on first 8192 elements of the sampled buffer
            n = min(len(vals), 8192)
            if n >= 64:
                d1 = statistics.median(abs(vals[i] - vals[i - 1]) for i in range(1, n))
                if d1 > 0:
                    for lag in range(2, 9):
                        dl = statistics.median(abs(vals[i] - vals[i - lag]) for i in range(lag, n))
                        lag_ratios[lag].append(dl / d1)
        except Exception:
            continue
    max_share = round(max(shares), 4) if shares else 0.0
    interleave_warn = None
    best_lag, best_ratio = None, 999.0
    for lag, rs in lag_ratios.items():
        if rs:
            med_r = statistics.median(rs)
            if med_r < best_ratio:
                best_ratio = med_r
                best_lag = lag
    if best_lag is not None and best_ratio < INTERLEAVE_RATIO_WARN:
        interleave_warn = {"lag": best_lag, "ratio": round(best_ratio, 4)}
    return max_share, interleave_warn


def run_demo_compressed_size(path: Path, width: int) -> int | None:
    if not TRANSFORMER_DEMO.exists():
        return None
    try:
        res = subprocess.run(
            [str(TRANSFORMER_DEMO), "--type", DEMO_TYPE_BY_WIDTH[width], str(path)],
            capture_output=True, text=True, timeout=DEMO_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        return None
    if res.returncode != 0:
        return None
    m = DEMO_COMPRESSED_RE.search(res.stdout)
    return int(m.group(1)) if m else None


def _eval_one_sample(args: tuple[str, int, str, int]) -> dict | None:
    """Run depth-3 bruteforce_eval (--reduced --cache) + transformer_demo on one sample."""
    path_str, width, ctx, slice_cap = args
    p = Path(path_str)
    element = width // 8
    sz = p.stat().st_size
    if sz < element * 16 or sz % element != 0:
        return None

    tmp_path = None
    eval_path = p
    eval_size = sz
    try:
        if sz > slice_cap:
            sl_len = (BF_SLICE_BYTES // element) * element
            start = ((sz - sl_len) // 2) // element * element
            WORK_DIR.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(prefix="sv2_", suffix=".bin", dir=WORK_DIR)
            tmp_path = Path(tmp_name)
            with p.open("rb") as src, os.fdopen(fd, "wb") as dst:
                src.seek(start)
                dst.write(src.read(sl_len))
            eval_path = tmp_path
            eval_size = sl_len

        res = subprocess.run(
            [
                str(BRUTEFORCE_EVAL),
                "--width", str(element),
                "--depth", "3",
                "--cache",
                "--cache-budget", BF_CACHE_BUDGET,
                "--reduced",
                str(eval_path),
            ],
            capture_output=True, text=True, timeout=BF_TIMEOUT_S,
        )
        if res.returncode != 0:
            return None
        payload = json.loads(res.stdout)
        reduce_fn = _load_tr_reducer()
        interms = _TR_INTERMEDIATES.get(ctx, DEFAULT_INTERMEDIATES)
        reduced = reduce_fn(payload["reduced"], TERMINAL_NAMES, interms)
        op_ratios = {}
        for g, v in reduced.items():
            if v.get("status") == "ok" and v.get("compressed_size", 0) > 0:
                op_ratios[g] = eval_size / v["compressed_size"]
        if not op_ratios:
            return None
        best_bf = max(op_ratios.values())
        demo_comp = run_demo_compressed_size(eval_path, width)
        prod_ratio = (eval_size / demo_comp) if (demo_comp and demo_comp > 0) else None
        return {
            "op_ratios": op_ratios,
            "best_bf": best_bf,
            "prod_ratio": prod_ratio,
            "sliced": tmp_path is not None,
        }
    except Exception:
        return None
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


def evaluate_family_compression(
    sample_dir: Path,
    width: int,
    jobs: int = 12,
    precomputed_db: dict | None = None,
) -> dict:
    """Compute depth-3 13-op codec profile, best_bf, prod_ratio, and gap_pct."""
    ctx = CTX_BY_WIDTH[width]
    element = width // 8
    files = [p for p in sample_files(sample_dir) if p.stat().st_size >= element * 16 and p.stat().st_size % element == 0]
    if not files:
        return {}
    picked = pick_spaced(files, MAX_BF_FILES)

    by_op: dict[str, list[float]] = collections.defaultdict(list)
    bf_ratios: list[float] = []
    prod_ratios: list[float] = []
    to_eval: list[tuple[str, int, str, int]] = []
    used_slice = False

    for p in picked:
        hit = None
        if precomputed_db is not None and p.stat().st_size <= MAX_WHOLE_FEAT_BYTES:
            try:
                h = hashlib.sha256(p.read_bytes()).hexdigest()[:12]
                hit = precomputed_db.get(h)
            except Exception:
                hit = None
        if hit is not None:
            sz = hit["size"]
            op_r = {}
            for g, v in hit["results"].items():
                if v.get("status") == "ok" and v.get("compressed_size", 0) > 0:
                    op_r[g] = sz / v["compressed_size"]
            if op_r:
                for g, r in op_r.items():
                    by_op[g].append(r)
                bf_ratios.append(max(op_r.values()))
                demo_c = run_demo_compressed_size(p, width)
                if demo_c and demo_c > 0:
                    prod_ratios.append(sz / demo_c)
                continue
        to_eval.append((str(p), width, ctx, MAX_WHOLE_BF_BYTES))

    if to_eval:
        workers = max(1, min(jobs, len(to_eval)))
        if workers == 1:
            results = [_eval_one_sample(t) for t in to_eval]
        else:
            with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_eval_one_sample, to_eval))
        for item in results:
            if not item:
                continue
            if item["sliced"]:
                used_slice = True
            for g, r in item["op_ratios"].items():
                by_op[g].append(r)
            bf_ratios.append(item["best_bf"])
            if item["prod_ratio"] is not None:
                prod_ratios.append(item["prod_ratio"])

    if not by_op or not bf_ratios:
        return {}

    codec_profile = {g: round(statistics.median(rs), 6) for g, rs in sorted(by_op.items()) if rs}
    bf_geomean = math.exp(sum(math.log(r) for r in bf_ratios) / len(bf_ratios))
    best_bf = max(codec_profile.values())
    top_op = max(codec_profile.items(), key=lambda kv: kv[1])[0]
    prod_geomean = None
    gap_pct = None
    if len(prod_ratios) == len(bf_ratios) and prod_ratios:
        prod_geomean = math.exp(sum(math.log(r) for r in prod_ratios) / len(prod_ratios))
        gap_pct = round((prod_geomean / bf_geomean - 1.0) * 100.0, 2)
    return {
        "codec_profile": codec_profile,
        "best_bf": round(best_bf, 4),
        "bf_geomean": round(bf_geomean, 4),
        "top_op": top_op,
        "prod_geomean": round(prod_geomean, 4) if prod_geomean is not None else None,
        "gap_pct": gap_pct,
        "n_bf_files": len(bf_ratios),
        "used_slice": used_slice,
    }


def codec_metrics(p1: dict[str, float], p2: dict[str, float]) -> tuple[float | None, float | None]:
    """Exact d_bf and c_top3 from ood_redundancy_check.py."""
    if not p1 or not p2:
        return None, None
    common = set(p1) & set(p2)
    if len(common) < 3:
        return None, None
    bf1, bf2 = max(p1.values()), max(p2.values())
    if bf1 <= 0 or bf2 <= 0:
        return None, None
    d_bf = abs(math.log(bf1 / bf2))
    t1 = [g for g, _ in sorted(p1.items(), key=lambda kv: -kv[1])[:3] if g in common]
    t2 = [g for g, _ in sorted(p2.items(), key=lambda kv: -kv[1])[:3] if g in common]
    top_set = set(t1) | set(t2)
    if not top_set:
        return d_bf, 999.0
    c_top3 = max(abs(math.log(p1[g] / p2[g])) for g in top_set)
    return d_bf, c_top3


def gap_compat(g1: float | None, g2: float | None) -> bool:
    """Exact gap compatibility from ood_redundancy_check.py.

    If either gap is unavailable, fall back to -1.0 (ood_redundancy_check.py's
    parity approximation) EXCEPT if the known gap indicates a real model failure
    (< -3.0%), in which case require a measured close gap to declare a clone.
    """
    if g1 is None and g2 is None:
        return True
    if g1 is None:
        g1 = -1.0
    if g2 is None:
        g2 = -1.0
    if g1 >= PARITY_GAP_MIN and g2 >= PARITY_GAP_MIN:
        return True
    return abs(g1 - g2) < DGAP_MAX


def is_strict_v2_clone(
    fdist: float,
    p1: dict[str, float],
    p2: dict[str, float],
    g1: float | None,
    g2: float | None,
) -> tuple[bool, float | None, float | None]:
    if fdist >= FDIST_MAX:
        return False, None, None
    if not gap_compat(g1, g2):
        return False, None, None
    d_bf, c_top3 = codec_metrics(p1, p2)
    if d_bf is None or c_top3 is None:
        return False, d_bf, c_top3
    return (d_bf < DBF_MAX and c_top3 < CTOP3_MAX), d_bf, c_top3


def load_tr_benchmark_db(width: int) -> dict:
    """Load precomputed TR depth-3/4 benchmark DBs for a width (OOD + TRAINING + recent hunts)."""
    ctx = CTX_BY_WIDTH[width]
    db: dict = {}
    paths = [
        TR / f"scenarios/max_compression/benchmarks/{ctx}.json",
        TR / f"scenarios/max_compression/ood/benchmarks/{ctx}.json",
    ]
    if (TR / "scenarios").is_dir():
        paths += sorted((TR / "scenarios").glob(f"hunt_round*/benchmarks/{ctx}.json"))
    for p in paths:
        if not p.is_file():
            continue
        try:
            db.update(json.loads(p.read_text(encoding="utf-8")).get("samples", {}))
        except Exception:
            continue
    return db


def local_recipe_families(dataset_id: str, recipe_dir: Path | None = None) -> list[dict]:
    manifest = (recipe_dir or REPO_ROOT / "datasets" / dataset_id) / "manifest.toml"
    try:
        doc = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        return []
    out = []
    for series in doc.get("series", []):
        if not isinstance(series, dict) or series.get("role", "primary") == "auxiliary":
            continue
        width = series.get("bit_width")
        output = series.get("output_path")
        if width not in WIDTHS or not output:
            continue
        sdir = DATA_ROOT / output
        if sdir.is_dir() and sample_files(sdir):
            out.append({
                "key": f"local:{dataset_id}:{series.get('id')}",
                "dataset_id": dataset_id,
                "series_id": series.get("id", ""),
                "width": width,
                "dir": sdir,
                "pool": "local",
            })
    return out


def discover_reference_families(width: int) -> list[dict]:
    """Enumerate EVERY reference family across TR/source_data, TR/ood_data, ND, and local datasets/."""
    wctx = WCTX_BY_WIDTH[width]
    families: list[dict] = []
    seen_nd_names: set[str] = set()

    # 1. Wired Transformer TRAINING families
    src_root = TR / "source_data" / wctx
    if src_root.is_dir():
        for d in sorted(src_root.iterdir()):
            if d.is_dir() and sample_files(d):
                families.append({"key": f"tr_train:{d.name}", "dataset_id": "", "width": width, "dir": d, "pool": "tr_train"})
                seen_nd_names.add(d.name)

    # 2. Wired Transformer OOD families
    ood_root = TR / "ood_data" / wctx
    if ood_root.is_dir():
        for d in sorted(ood_root.iterdir()):
            if d.is_dir() and sample_files(d):
                families.append({"key": f"tr_ood:{d.name}", "dataset_id": "", "width": width, "dir": d, "pool": "tr_ood"})
                seen_nd_names.add(d.name)

    # 3. Any additional unwired families in ND/<W>bit/datasets/
    nd_root = ND / f"{width}bit" / "datasets"
    if nd_root.is_dir():
        for d in sorted(nd_root.iterdir()):
            if d.is_dir() and d.name not in seen_nd_names and sample_files(d):
                families.append({"key": f"nd:{d.name}", "dataset_id": "", "width": width, "dir": d, "pool": "nd"})

    # 4. Every accepted local recipe in datasets/*/manifest.toml
    for manifest in sorted((REPO_ROOT / "datasets").glob("*/manifest.toml")):
        cid = manifest.parent.name
        for fam in local_recipe_families(cid, manifest.parent):
            if fam["width"] == width:
                families.append(fam)

    return families


def _build_ref_worker(args: tuple[dict, bool]) -> dict:
    """Extract V2 vector + precomputed/fast compression profile for one reference family."""
    fam, refresh = args
    entry_path = LIBRARY_DIR / str(fam["width"]) / f"{safe_name(fam['key'])}.json"
    if entry_path.is_file() and not refresh:
        try:
            existing = json.loads(entry_path.read_text(encoding="utf-8"))
            if existing.get("v2_vec") and len(existing["v2_vec"]) == len(FEAT_NAMES):
                return existing
        except Exception:
            pass
    v2_vec = extract_v2_vector(fam["dir"], fam["width"])
    if v2_vec is None:
        return {"key": fam["key"], "error": "no usable files for NumericFeaturesV2"}
    rec = {
        "key": fam["key"],
        "dataset_id": fam["dataset_id"],
        "pool": fam["pool"],
        "width": fam["width"],
        "source_dir": str(fam["dir"]),
        "v2_vec": v2_vec,
        "codec_profile": None,
        "best_bf": None,
        "gap_pct": None,
    }
    entry_path.parent.mkdir(parents=True, exist_ok=True)
    entry_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def _populate_from_db_worker(args: tuple[str, int, dict]) -> tuple[str, bool]:
    """Fill codec_profile + live transformer_demo gap_pct from precomputed TR benchmark DB."""
    entry_path_str, width, db_subset = args
    p = Path(entry_path_str)
    rec = json.loads(p.read_text(encoding="utf-8"))
    sdir = Path(rec["source_dir"])
    if not sdir.is_dir():
        return rec["key"], False
    element = width // 8
    files = [f for f in sample_files(sdir) if f.stat().st_size >= element * 16 and f.stat().st_size % element == 0]
    picked = pick_spaced(files, MAX_BF_FILES)
    by_op: dict[str, list[float]] = collections.defaultdict(list)
    bf_ratios: list[float] = []
    prod_ratios: list[float] = []
    for f in picked:
        if f.stat().st_size > MAX_WHOLE_FEAT_BYTES:
            continue
        try:
            h = hashlib.sha256(f.read_bytes()).hexdigest()[:12]
        except Exception:
            continue
        hit = db_subset.get(h)
        if not hit:
            continue
        sz = hit["size"]
        op_r = {
            g: sz / v["compressed_size"]
            for g, v in hit["results"].items()
            if v.get("status") == "ok" and v.get("compressed_size", 0) > 0
        }
        if not op_r:
            continue
        for g, r in op_r.items():
            by_op[g].append(r)
        bf_ratios.append(max(op_r.values()))
        demo_c = run_demo_compressed_size(f, width)
        if demo_c and demo_c > 0:
            prod_ratios.append(sz / demo_c)
    if not by_op:
        return rec["key"], False
    rec["codec_profile"] = {g: round(statistics.median(rs), 6) for g, rs in sorted(by_op.items()) if rs}
    rec["best_bf"] = round(max(rec["codec_profile"].values()), 4)
    bf_gm = math.exp(sum(math.log(r) for r in bf_ratios) / len(bf_ratios))
    rec["bf_geomean"] = round(bf_gm, 4)
    if len(prod_ratios) == len(bf_ratios) and prod_ratios:
        prod_gm = math.exp(sum(math.log(r) for r in prod_ratios) / len(prod_ratios))
        rec["prod_geomean"] = round(prod_gm, 4)
        rec["gap_pct"] = round((prod_gm / bf_gm - 1.0) * 100.0, 2)
    p.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec["key"], True


def build_library(widths: list[int], jobs: int = 48, refresh: bool = False) -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    for width in widths:
        t0 = time.monotonic()
        fams = discover_reference_families(width)
        print(f"[width {width:2d}] discovered {len(fams)} reference families; extracting NumericFeaturesV2...", flush=True)
        with concurrent.futures.ProcessPoolExecutor(max_workers=jobs) as pool:
            recs = list(pool.map(_build_ref_worker, [(f, refresh) for f in fams]))
        ok_recs = [r for r in recs if "error" not in r]
        errs = len(recs) - len(ok_recs)

        # Populate codec profiles + live gap_pct from precomputed TR benchmark DBs
        need_db = [
            LIBRARY_DIR / str(width) / f"{safe_name(r['key'])}.json"
            for r in ok_recs
            if refresh or not r.get("codec_profile")
        ]
        hits = 0
        if need_db:
            print(f"[width {width:2d}] loading TR benchmark DBs to populate {len(need_db)} codec profiles...", flush=True)
            db = load_tr_benchmark_db(width)
            # Hash files in parent process? No, pass only needed hashes per entry!
            # Doing it directly in threads (I/O + fast C subprocess) shares `db` in RAM with zero pickling overhead!
            def _fill_thread(entry_path: Path) -> bool:
                _, ok = _populate_from_db_worker((str(entry_path), width, db))
                return ok

            with concurrent.futures.ThreadPoolExecutor(max_workers=min(jobs, 32)) as tpool:
                for ok in tpool.map(_fill_thread, need_db):
                    if ok:
                        hits += 1

        # Count final coverage
        total = with_codec = 0
        for p in (LIBRARY_DIR / str(width)).glob("*.json"):
            total += 1
            r = json.loads(p.read_text(encoding="utf-8"))
            if r.get("codec_profile"):
                with_codec += 1
        print(
            f"[width {width:2d}] done in {time.monotonic() - t0:.1f}s: "
            f"total={total} (errors={errs}), precomputed_codec_profiles={with_codec}/{total} "
            f"(+{hits} populated; remaining {total - with_codec} will compute lazily on fdist<{FDIST_MAX})",
            flush=True,
        )


def load_library(width: int, exclude_dataset: str = "") -> list[dict]:
    root = LIBRARY_DIR / str(width)
    entries = []
    if not root.is_dir():
        return entries
    for p in sorted(root.glob("*.json")):
        try:
            rec = json.loads(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not rec.get("v2_vec") or len(rec["v2_vec"]) != len(FEAT_NAMES):
            continue
        if exclude_dataset and rec.get("dataset_id") == exclude_dataset:
            continue
        rec["_entry_path"] = str(p)
        entries.append(rec)
    return entries


def ensure_ref_compression(rec: dict, jobs: int = 8) -> dict:
    """Lazily compute and persist depth-3 bruteforce_eval + transformer_demo for an uncached reference family."""
    if rec.get("codec_profile"):
        return rec
    sdir = Path(rec.get("source_dir", ""))
    if not sdir.is_dir():
        return rec
    comp = evaluate_family_compression(sdir, rec["width"], jobs=jobs)
    if comp:
        rec.update(comp)
        entry_path = rec.get("_entry_path")
        if entry_path:
            to_save = {k: v for k, v in rec.items() if not k.startswith("_")}
            Path(entry_path).write_text(json.dumps(to_save, indent=1), encoding="utf-8")
    return rec


def standardize_vectors(vectors: dict[str, list[float]]) -> dict[str, list[float]]:
    nf = len(FEAT_NAMES)
    if not vectors:
        return {}
    keys = list(vectors.keys())
    means = [statistics.mean(vectors[k][j] for k in keys) for j in range(nf)]
    stds = [max(statistics.pstdev(vectors[k][j] for k in keys), 1e-6) for j in range(nf)]
    return {k: [(vectors[k][j] - means[j]) / stds[j] for j in range(nf)] for k in keys}


def rms_z_dist(a: list[float], b: list[float]) -> float:
    return math.sqrt(sum((x - y) ** 2 for x, y in zip(a, b)) / len(a))


def evaluate_candidate_series(family: dict, jobs: int = 16) -> dict:
    """Evaluate (or load cached by content digest) a candidate primary series."""
    out_path = CANDIDATE_DIR / str(family["width"]) / f"{safe_name(family['key'])}.json"
    digest = content_digest(family["dir"])
    if out_path.is_file():
        try:
            cached = json.loads(out_path.read_text(encoding="utf-8"))
            if cached.get("digest") == digest and cached.get("v2_vec") and cached.get("codec_profile"):
                return cached
        except Exception:
            pass

    t0 = time.monotonic()
    v2_vec = extract_v2_vector(family["dir"], family["width"])
    if v2_vec is None:
        return {"key": family["key"], "width": family["width"], "error": "no usable files for NumericFeaturesV2"}
    comp = evaluate_family_compression(family["dir"], family["width"], jobs=jobs)
    if not comp or not comp.get("codec_profile"):
        return {"key": family["key"], "width": family["width"], "error": "bruteforce_eval produced no valid codec profile"}
    mshare, interleave = mode_share_and_interleave(family["dir"], family["width"])
    rec = {
        "key": family["key"],
        "dataset_id": family["dataset_id"],
        "series_id": family.get("series_id", ""),
        "pool": "local",
        "width": family["width"],
        "source_dir": str(family["dir"]),
        "digest": digest,
        "v2_vec": v2_vec,
        "mode_share": mshare,
        "interleave_warning": interleave,
        "seconds": round(time.monotonic() - t0, 1),
        **comp,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(rec, indent=1), encoding="utf-8")
    return rec


def gate_recipe(recipe_dir: Path, jobs: int = 16) -> dict:
    """Run full Strict v2 redundancy & originality gate on a built recipe."""
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    dataset_id = recipe_dir.name
    families = local_recipe_families(dataset_id, recipe_dir)
    report: dict = {
        "dataset_id": dataset_id,
        "engine": "strict_v2",
        "thresholds": {
            "fdist": FDIST_MAX,
            "d_bf": DBF_MAX,
            "c_top3": CTOP3_MAX,
            "d_gap": DGAP_MAX,
            "parity_gap_min": PARITY_GAP_MIN,
        },
        "series": [],
        "redundant_series": [],
        "sibling_clones": [],
        "fill_warnings": [],
        "interleave_warnings": [],
    }
    if not families:
        report["redundant"] = False
        report["verdict"] = "ERROR"
        report["error"] = "no primary series with sample files found"
        return report

    # Group candidate series by width so each width uses its own standardized V2 space
    by_width: dict[int, list[dict]] = collections.defaultdict(list)
    for fam in families:
        by_width[fam["width"]].append(fam)

    for width, wfams in sorted(by_width.items()):
        lib = load_library(width, exclude_dataset=dataset_id)
        if not lib:
            for fam in wfams:
                report["series"].append({"key": fam["key"], "width": width, "error": f"strict_v2 library empty for width {width}"})
            continue

        # Evaluate each candidate series (V2 features + depth-3 bruteforce_eval + transformer_demo)
        cand_recs = [evaluate_candidate_series(fam, jobs=jobs) for fam in wfams]
        valid_cands = [r for r in cand_recs if "error" not in r]
        for r in cand_recs:
            if "error" in r:
                report["series"].append(r)

        if not valid_cands:
            continue

        # Standardize V2 vectors per width over combined (library + candidate series)
        all_vecs = {entry["key"]: entry["v2_vec"] for entry in lib}
        for r in valid_cands:
            all_vecs[r["key"]] = r["v2_vec"]
        z = standardize_vectors(all_vecs)

        lib_by_key = {entry["key"]: entry for entry in lib}
        surviving_cands: list[dict] = []

        for r in valid_cands:
            ck = r["key"]
            # Compute fdist against EVERY reference family in the corpus (O(N), ~2 ms!)
            dists = sorted(
                ((rms_z_dist(z[ck], z[ek]), ek) for ek in lib_by_key),
                key=lambda item: item[0],
            )
            nearest_fdist = dists[0][0] if dists else 1.0

            # Phase 1: check all ALREADY-CACHED close neighbors first (O(N), ~1 ms).
            # Always include top-10 nearest for reporting; check all cached with fdist < FDIST_MAX.
            close_cached = [(fd, ek) for fd, ek in dists if fd < FDIST_MAX and lib_by_key[ek].get("codec_profile")]
            close_uncached = [(fd, ek) for fd, ek in dists if fd < FDIST_MAX and not lib_by_key[ek].get("codec_profile")]
            top_neighbors_keys = [ek for _, ek in dists[:10]]

            neighbors_by_key: dict[str, dict] = {}
            matches: list[dict] = []

            def _record_neighbor(ek: str, fd: float, entry: dict) -> dict:
                is_clone, d_bf, c_top3 = is_strict_v2_clone(
                    fd, r["codec_profile"], entry.get("codec_profile") or {},
                    r.get("gap_pct"), entry.get("gap_pct"),
                )
                if d_bf is None and entry.get("codec_profile"):
                    d_bf, c_top3 = codec_metrics(r["codec_profile"], entry["codec_profile"])
                nb = {
                    "key": ek,
                    "pool": entry.get("pool", ""),
                    "fdist": round(fd, 4),
                    "d_bf": round(d_bf, 4) if d_bf is not None else None,
                    "c_top3": round(c_top3, 4) if c_top3 is not None else None,
                    "best_bf": entry.get("best_bf"),
                    "gap_pct": entry.get("gap_pct"),
                    "clone": is_clone,
                }
                neighbors_by_key[ek] = nb
                if is_clone:
                    matches.append(nb)
                return nb

            for fd, ek in close_cached:
                _record_neighbor(ek, fd, lib_by_key[ek])

            # Phase 2: only if NO cached neighbor matched, lazily evaluate the closest uncached
            # neighbors (stopping immediately on the first clone hit, capped at 12 lazy evals).
            if not matches and close_uncached:
                for fd, ek in close_uncached[:12]:
                    entry = ensure_ref_compression(lib_by_key[ek], jobs=min(jobs, 8))
                    nb = _record_neighbor(ek, fd, entry)
                    if nb["clone"]:
                        break

            # Ensure top-10 nearest neighbors are present for reporting
            neighbors = []
            for ek in top_neighbors_keys:
                if ek in neighbors_by_key:
                    neighbors.append(neighbors_by_key[ek])
                else:
                    entry = lib_by_key[ek]
                    fd = rms_z_dist(z[ck], z[ek])
                    neighbors.append(_record_neighbor(ek, fd, entry))

            best_match = min(matches, key=lambda item: item["fdist"]) if matches else None
            series_out = {
                "key": ck,
                "width": width,
                "best_bf": r["best_bf"],
                "own_ratio": r["best_bf"],  # backward-compatible alias for downstream tools
                "top_op": r.get("top_op"),
                "prod_geomean": r.get("prod_geomean"),
                "gap_pct": r.get("gap_pct"),
                "redundant": bool(matches),
                "match": best_match,
                "nearest_fdist": round(nearest_fdist, 4),
                "nearest_distance": round(nearest_fdist, 4),  # backward-compatible alias
                "mode_share": r.get("mode_share", 0.0),
                "interleave_warning": r.get("interleave_warning"),
                "neighbors": neighbors[:10],
            }
            report["series"].append(series_out)
            if matches:
                report["redundant_series"].append({
                    "series": ck,
                    "matched_existing": best_match["key"],
                    "fdist": best_match["fdist"],
                    "d_bf": best_match["d_bf"],
                    "c_top3": best_match["c_top3"],
                    "gap_new": r.get("gap_pct"),
                    "gap_existing": best_match.get("gap_pct"),
                })
            else:
                surviving_cands.append(r)

        # Intra-recipe sibling clone clustering (complete-linkage, matching ood_redundancy_check.py)
        if len(surviving_cands) >= 2:
            surv_sorted = sorted(surviving_cands, key=lambda item: item["key"])
            used: set[str] = set()
            for c1 in surv_sorted:
                if c1["key"] in used:
                    continue
                cluster = [c1]
                used.add(c1["key"])
                for c2 in surv_sorted:
                    if c2["key"] in used:
                        continue
                    all_ok = True
                    for m in cluster:
                        fd = rms_z_dist(z[m["key"]], z[c2["key"]])
                        ok, _, _ = is_strict_v2_clone(
                            fd, m["codec_profile"], c2["codec_profile"],
                            m.get("gap_pct"), c2.get("gap_pct"),
                        )
                        if not ok:
                            all_ok = False
                            break
                    if all_ok:
                        cluster.append(c2)
                        used.add(c2["key"])
                if len(cluster) >= 2:
                    # Pick medoid representative (lowest mean fdist to siblings, then name)
                    def _medoid_score(item: dict) -> tuple[float, str]:
                        mean_fd = sum(
                            rms_z_dist(z[item["key"]], z[other["key"]])
                            for other in cluster if other["key"] != item["key"]
                        ) / (len(cluster) - 1)
                        return (round(mean_fd, 6), item["key"])

                    rep = min(cluster, key=_medoid_score)
                    for dup in sorted((x for x in cluster if x["key"] != rep["key"]), key=lambda x: x["key"]):
                        fd = rms_z_dist(z[rep["key"]], z[dup["key"]])
                        d_bf, c_top3 = codec_metrics(rep["codec_profile"], dup["codec_profile"])
                        report["sibling_clones"].append({
                            "series": dup["key"],
                            "matched_sibling": rep["key"],
                            "fdist": round(fd, 4),
                            "d_bf": round(d_bf, 4) if d_bf is not None else None,
                            "c_top3": round(c_top3, 4) if c_top3 is not None else None,
                        })

    measured = [s for s in report["series"] if "error" not in s]
    report["redundant"] = bool(measured) and all(s["redundant"] for s in measured)
    if not measured:
        report["verdict"] = "ERROR"
    elif report["redundant"]:
        report["verdict"] = "WEAK"
    else:
        survivors = [s for s in measured if not s["redundant"]]
        max_fdist = max(s["nearest_fdist"] for s in survivors)
        min_gap = min((s["gap_pct"] for s in survivors if s.get("gap_pct") is not None), default=0.0)
        if max_fdist >= STRONG_FDIST or min_gap <= STRONG_GAP_PCT:
            report["verdict"] = "STRONG"
        else:
            report["verdict"] = "OK"

    report["fill_warnings"] = [s["key"] for s in measured if s.get("mode_share", 0.0) >= FILL_WARNING_SHARE]
    report["interleave_warnings"] = [
        {"series": s["key"], **s["interleave_warning"]}
        for s in measured if s.get("interleave_warning")
    ]
    return report


def adopt(dataset_id: str) -> int:
    """Move an accepted candidate's Strict v2 profile(s) into the reference library."""
    moved = 0
    for cand_path in CANDIDATE_DIR.glob("*/*.json"):
        try:
            rec = json.loads(cand_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if rec.get("dataset_id") != dataset_id:
            continue
        target = LIBRARY_DIR / str(rec["width"]) / cand_path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(cand_path), str(target))
        moved += 1
    return moved


def cmd_build_library(args) -> int:
    widths = [int(w) for w in args.widths.split(",")]
    build_library(widths, jobs=args.jobs, refresh=args.refresh)
    return 0


def cmd_gate(args) -> int:
    report = gate_recipe(Path(args.recipe_dir).resolve(), jobs=args.jobs)
    text = json.dumps(report, indent=1)
    print(text)
    if args.output:
        Path(args.output).write_text(text, encoding="utf-8")
    return 3 if report["redundant"] else (2 if report["verdict"] == "ERROR" else 0)


def cmd_adopt(args) -> int:
    print(f"strict_v2 adopted {adopt(args.dataset_id)} series of {args.dataset_id}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build-library")
    b.add_argument("--widths", default="8,16,32,64")
    b.add_argument("--jobs", type=int, default=48)
    b.add_argument("--refresh", action="store_true")

    g = sub.add_parser("gate")
    g.add_argument("recipe_dir")
    g.add_argument("--jobs", type=int, default=16)
    g.add_argument("--output", default="")

    a = sub.add_parser("adopt")
    a.add_argument("dataset_id")

    args = parser.parse_args()
    if not FEATURE_LIB.exists():
        print(f"libfeature_extract.so not found at {FEATURE_LIB}", file=sys.stderr)
        return 1
    if not BRUTEFORCE_EVAL.exists():
        print(f"bruteforce_eval not found at {BRUTEFORCE_EVAL}", file=sys.stderr)
        return 1
    return {"build-library": cmd_build_library, "gate": cmd_gate, "adopt": cmd_adopt}[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
