"""Build / verify CoilStellaration coilset normalized field-error samples.

Inputs (all local, fetched by download.sh at the pinned commit):
  * metrics/part-0.parquet: 1715 rows (id, json) in 39 row groups; every json
    cell is the full metrics object of one optimized coilset. Large arrays are
    {"dapper_is_blob": true, "file_suffix": ".npy", "content": <base64 .npy>}.
  * results/<part>.prefix.bin + .footer.bin: the leading byte range of each of
    the four `results` parquet files (through the regcoil_metrics_id and
    desc_metrics_id column chunks) plus its footer. Those two columns say
    whether a metrics object belongs to a REGCOIL coilset or a DESC-refined one.

Outputs: one sample per coilset, raw little-endian IEEE-754 float64, the source
doubles written unchanged (C order):
  * <origin>_normalized_field_error_f64: (81, 161) |B.n|/|B| on the boundary grid
with origin in {desc, regcoil}. coil_curvatures was measured by zlsim as
compression-equivalent to an accepted f64 family and is not emitted.
"""

from __future__ import annotations

import argparse
import ast
import base64
import binascii
import hashlib
import json
import math
import os
import struct
import sys
import time
from array import array
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import minipq  # noqa: E402

DATASET_ID = "hf_coilstellaration_coilset_field_error_curvature_f64"
METRICS_FILE = "metrics/part-0.parquet"
METRICS_ROWS = 1715
METRICS_ROW_GROUPS = 39
RESULTS_PARTS = {  # name -> (full file size, rows)
    "eval-part-0": (14901913, 13299),
    "train-part-0": (103096455, 100000),
    "train-part-1": (161336915, 100000),
    "train-part-2": (30101422, 53250),
}
RESULTS_TOTAL_METRICS_IDS = 343272  # dataset card: metrics subset has 343,272 rows
ORIGINS = ("desc", "regcoil")
FIELD_SHAPE = (81, 161)
N_COILS_RANGE = (4, 8)  # card: 4 to 8 coils per half-period
MIN_SAMPLES_PER_SERIES = 5
NFP_RANGE = (2, 3, 4, 5)  # card: 2 to 5 field periods
GRID_TOL = 1e-12
SERIES = {
    ("desc", "normalized_field_error"): "desc_normalized_field_error_f64",
    ("regcoil", "normalized_field_error"): "regcoil_normalized_field_error_f64",
}
FIELDS = ("normalized_field_error",)


class RowReject(Exception):
    """Row rejection; the message is '<specific category> | <detail>' and the category is counted."""

    @property
    def category(self):
        return str(self).split(" | ", 1)[0]


# ------------------------------------------------------------ range file ----


class RangeFile:
    """Read-only file object over sparse (offset, bytes) segments of a larger file."""

    def __init__(self, segments):
        self.segs = sorted(segments)
        self.pos = 0

    def seek(self, pos, whence=0):
        if whence != 0:
            raise ValueError("only absolute seeks are supported")
        self.pos = pos

    def read(self, n=-1):
        for off, data in self.segs:
            if off <= self.pos < off + len(data):
                rel = self.pos - off
                out = data[rel : rel + n] if n >= 0 else data[rel:]
                self.pos += len(out)
                return out
        raise IOError(f"offset {self.pos} is outside the downloaded byte ranges")


# ------------------------------------------------------------------ npy -----


def parse_npy(raw):
    """Return (descr, fortran_order, shape, payload) of a .npy v1/v2/v3 blob."""
    if raw[:6] != b"\x93NUMPY":
        raise RowReject("npy blob without NUMPY magic")
    major = raw[6]
    if major == 1:
        hlen = struct.unpack_from("<H", raw, 8)[0]
        hoff = 10
    elif major in (2, 3):
        hlen = struct.unpack_from("<I", raw, 8)[0]
        hoff = 12
    else:
        raise RowReject(f"npy unsupported version | {major}")
    try:
        header = ast.literal_eval(raw[hoff : hoff + hlen].decode("latin1"))
    except (ValueError, SyntaxError) as exc:
        raise RowReject(f"npy bad header | {exc}") from None
    if not isinstance(header, dict) or set(header) != {"descr", "fortran_order", "shape"}:
        raise RowReject(f"npy unexpected header keys | {header!r}")
    shape = tuple(header["shape"])
    payload = raw[hoff + hlen :]
    return header["descr"], header["fortran_order"], shape, payload


def shortest_float(text):
    """json parse_float hook: accept a decimal only if it is the shortest round-trip form of its double.

    Some metrics rows store arrays as JSON nested lists of decimals instead of .npy blobs. The
    writer used a shortest round-trip formatter (digits identical to Python repr, different
    exponent/positional style, e.g. '7.175290419593477e-6'). Requiring Decimal(text) ==
    Decimal(repr(float(text))) proves float(text) is exactly the double the writer serialized.
    """
    f = float(text)
    r = repr(f)
    if r != text and Decimal(text) != Decimal(r):
        raise RowReject(f"json decimal not shortest round-trip | {text}")
    return f


def reject_constant(name):
    raise RowReject(f"json non-finite constant | {name}")


def decode_f64_blob(obj, key):
    """Return (shape, little-endian float64 payload, encoding) for an array field.

    Two encodings occur in metrics/part-0: a dapper blob holding a C-order little-endian
    float64 .npy file (base64), and a rectangular JSON nested list of decimals.
    """
    blob = obj.get(key)
    if blob is None:
        raise RowReject(f"{key} missing or null")
    if isinstance(blob, list):
        return decode_f64_list(blob, key)
    if not isinstance(blob, dict) or blob.get("dapper_is_blob") is not True or blob.get("file_suffix") != ".npy":
        raise RowReject(f"{key} neither .npy blob nor JSON list")
    try:
        raw = base64.b64decode(blob["content"], validate=True)
    except (binascii.Error, KeyError, TypeError) as exc:
        raise RowReject(f"{key} bad base64 | {exc}") from None
    if "content_length" in blob and blob["content_length"] != len(raw):
        raise RowReject(f"{key} content_length mismatch | {blob['content_length']} != {len(raw)}")
    descr, fortran, shape, payload = parse_npy(raw)
    if descr != "<f8" or fortran is not False:
        raise RowReject(f"{key} npy not C-order <f8 | descr={descr!r} fortran_order={fortran!r}")
    count = 1
    for d in shape:
        count *= d
    if len(payload) != 8 * count:
        raise RowReject(f"{key} npy payload size mismatch | {len(payload)} bytes != 8*{count}")
    return shape, payload, "npy_blob"


def decode_f64_list(value, key):
    """Pack a rectangular JSON nested list of floats (C order) into little-endian float64 bytes."""
    shape = []
    v = value
    while isinstance(v, list):
        if not v:
            raise RowReject(f"{key} JSON list empty")
        shape.append(len(v))
        v = v[0]
    flat = []

    def walk(node, depth):
        if len(node) != shape[depth]:
            raise RowReject(f"{key} JSON list ragged")
        if depth == len(shape) - 1:
            for x in node:
                if type(x) is not float:
                    raise RowReject(f"{key} JSON list non-float element | {type(x).__name__}")
            flat.extend(node)
        else:
            for child in node:
                if not isinstance(child, list):
                    raise RowReject(f"{key} JSON list ragged")
                walk(child, depth + 1)

    walk(value, 0)
    return tuple(shape), struct.pack("<%dd" % len(flat), *flat), "json_decimal_list"


def check_values(payload, key, nonnegative=False):
    """Return (min, max) of the stored doubles; reject non-finite or constant arrays."""
    vals = array("d")
    vals.frombytes(payload)
    if sys.byteorder != "little":
        vals.byteswap()
    lo = min(vals)
    hi = max(vals)
    if not (math.isfinite(lo) and math.isfinite(hi)) or any(v != v for v in vals):
        raise RowReject(f"{key} non-finite value")
    if lo == hi:
        raise RowReject(f"{key} constant array")
    if nonnegative and lo < 0:
        raise RowReject(f"{key} negative value | {lo}")
    return lo, hi


def check_surface_grid(payload):
    """Check surf_eval_coords against the fixed boundary lattice and return nfp.

    In flat C order the poloidal angle varies fastest: theta_k = (k + 1/2) pi / 81
    (81 points over half a poloidal turn), and the toroidal angle slowest:
    zeta_j = 2 pi j / (161 nfp) (161 stations over one field period).
    """
    g = array("d")
    g.frombytes(payload)
    if sys.byteorder != "little":
        g.byteswap()
    n_theta, n_zeta = FIELD_SHAPE
    n = n_theta * n_zeta
    step = g[n + n_theta]
    if not step > 0:
        raise RowReject("surf_eval_coords bad toroidal step")
    nfp = round(2 * math.pi / (n_zeta * step))
    if nfp not in NFP_RANGE or abs(n_zeta * nfp * step - 2 * math.pi) > 1e-9:
        raise RowReject(f"surf_eval_coords toroidal step not one field period | {step}")
    for i in range(n):
        if abs(g[i] - ((i % n_theta) + 0.5) * math.pi / n_theta) > GRID_TOL:
            raise RowReject("surf_eval_coords poloidal angles off lattice")
        if abs(g[n + i] - (i // n_theta) * step) > GRID_TOL:
            raise RowReject("surf_eval_coords toroidal angles off lattice")
    return nfp


def extract_row(doc_bytes):
    """Parse one metrics json cell; return dict of the two arrays or raise RowReject."""
    try:
        obj = json.loads(doc_bytes, parse_float=shortest_float, parse_constant=reject_constant)
    except (ValueError, UnicodeDecodeError) as exc:
        raise RowReject(f"json invalid | {exc}") from None
    if not isinstance(obj, dict):
        raise RowReject("json not an object")
    # Metadata only (recorded in the index): null in 55 part-0 rows, otherwise an int in 4..8.
    n_coils = obj.get("n_coils_per_half_period")
    if n_coils is not None and (type(n_coils) is not int or not N_COILS_RANGE[0] <= n_coils <= N_COILS_RANGE[1]):
        raise RowReject(f"n_coils_per_half_period out of range | {n_coils!r}")
    shape_f, pay_f, enc_f = decode_f64_blob(obj, "normalized_field_error")
    if shape_f != FIELD_SHAPE:
        raise RowReject(f"normalized_field_error wrong shape | {shape_f}")
    lo_f, hi_f = check_values(pay_f, "normalized_field_error", nonnegative=True)
    shape_g, pay_g, _ = decode_f64_blob(obj, "surf_eval_coords")
    if shape_g != (2,) + FIELD_SHAPE:
        raise RowReject(f"surf_eval_coords wrong shape | {shape_g}")
    nfp = check_surface_grid(pay_g)
    return {
        "n_coils": n_coils,
        "n_field_periods": nfp,
        "normalized_field_error": (shape_f, pay_f, lo_f, hi_f, enc_f),
    }


# ------------------------------------------------------------- parquet io ---


def load_origin_map(downloads):
    """Map every metrics id to 'regcoil' or 'desc' from the results id columns."""
    origin = {}
    per_part = {}
    for name, (size, rows) in RESULTS_PARTS.items():
        prefix = open(os.path.join(downloads, "results", f"{name}.prefix.bin"), "rb").read()
        footer = open(os.path.join(downloads, "results", f"{name}.footer.bin"), "rb").read()
        meta, _ = minipq.read_footer(footer, size)
        info = minipq.describe(meta)
        if info["num_rows"] != rows or len(info["row_groups"]) != 1:
            raise SystemExit(f"results {name}: rows {info['num_rows']} groups {len(info['row_groups'])}")
        leaves = {l["name"]: l for l in info["leaves"]}
        cols = {c["path"]: c for c in info["row_groups"][0]["columns"]}
        fh = RangeFile([(0, prefix), (size - len(footer), footer)])
        counts = {}
        for kind in ("regcoil", "desc"):
            path = f"{kind}_metrics_id"
            max_def = 1 if leaves[path]["repetition"] == 1 else 0
            n = 0
            for value in minipq.iter_byte_array_column(fh, cols[path], max_def):
                if value is None:
                    continue
                mid = value.decode("ascii")
                prev = origin.get(mid)
                if prev is not None and prev != kind:
                    raise SystemExit(f"metrics id {mid} is referenced as both {prev} and {kind}")
                origin[mid] = kind
                n += 1
            counts[kind] = n
        per_part[name] = counts
    if len(origin) != RESULTS_TOTAL_METRICS_IDS:
        raise SystemExit(f"results reference {len(origin)} metrics ids, expected {RESULTS_TOTAL_METRICS_IDS}")
    return origin, per_part


def iter_metrics_rows(downloads):
    """Yield (row_group, row_in_group, global_row, metrics_id, json_bytes) streaming one row group at a time."""
    path = os.path.join(downloads, METRICS_FILE)
    size = os.path.getsize(path)
    with open(path, "rb") as fh:
        fh.seek(max(0, size - (1 << 20)))
        meta, _ = minipq.read_footer(fh.read(), size)
        info = minipq.describe(meta)
        if [l["name"] for l in info["leaves"]] != ["id", "json"] or info["num_rows"] != METRICS_ROWS:
            raise SystemExit(f"metrics: unexpected schema/rows {info['leaves']} {info['num_rows']}")
        if len(info["row_groups"]) != METRICS_ROW_GROUPS:
            raise SystemExit(f"metrics: {len(info['row_groups'])} row groups, expected {METRICS_ROW_GROUPS}")
        defs = [1 if l["repetition"] == 1 else 0 for l in info["leaves"]]
        global_row = 0
        for rg_i, rg in enumerate(info["row_groups"]):
            id_col, js_col = rg["columns"]
            ids = list(minipq.iter_byte_array_column(fh, id_col, defs[0]))
            docs = list(minipq.iter_byte_array_column(fh, js_col, defs[1]))
            if len(ids) != rg["num_rows"] or len(docs) != rg["num_rows"]:
                raise SystemExit(f"metrics row group {rg_i}: value count mismatch")
            for k, (mid, doc) in enumerate(zip(ids, docs)):
                yield rg_i, k, global_row, (mid.decode("ascii") if mid is not None else None), doc
                global_row += 1
            del ids, docs
    if global_row != METRICS_ROWS:
        raise SystemExit(f"metrics: decoded {global_row} rows, expected {METRICS_ROWS}")


def derive(downloads, on_sample):
    """Decode all inputs and call on_sample(record) for every emitted sample; return stats."""
    origin, per_part = load_origin_map(downloads)
    stats = {
        "metrics_rows": 0,
        "accepted_coilsets": {o: 0 for o in ORIGINS},
        "accepted_source_encoding": {},
        "rejected": {},
        "n_field_periods": {},
        "results_metrics_id_counts": per_part,
        "results_metrics_ids_total": len(origin),
    }
    seen_ids = set()
    seen_hash = set()
    for rg_i, k, grow, mid, doc in iter_metrics_rows(downloads):
        stats["metrics_rows"] += 1
        kind = None
        try:
            if mid is None or doc is None:
                raise RowReject("null id or json")
            if mid in seen_ids:
                raise RowReject("duplicate metrics id")
            kind = origin.get(mid)
            if kind is None:
                raise RowReject("metrics id not referenced by results")
            row = extract_row(doc)
            h = hashlib.sha256(row["normalized_field_error"][1]).hexdigest()
            if h in seen_hash:
                raise RowReject("duplicate array content")
        except RowReject as exc:
            reason = f"{kind or 'unmapped'}: {exc.category}"
            stats["rejected"][reason] = stats["rejected"].get(reason, 0) + 1
            continue
        seen_ids.add(mid)
        seen_hash.add(h)
        stats["accepted_coilsets"][kind] += 1
        key = f"{kind}_nfp{row['n_field_periods']}_ncoils{row['n_coils'] if row['n_coils'] is not None else 'null'}"
        stats["n_field_periods"][key] = stats["n_field_periods"].get(key, 0) + 1
        enc_key = f"{kind}_{row['normalized_field_error'][4]}"
        stats["accepted_source_encoding"][enc_key] = stats["accepted_source_encoding"].get(enc_key, 0) + 1
        for field in FIELDS:
            shape, payload, lo, hi, enc = row[field]
            on_sample(
                {
                    "series_id": SERIES[(kind, field)],
                    "file_name": f"part0_r{grow:04d}_{mid}.bin",
                    "payload": payload,
                    "shape": list(shape),
                    "min": lo,
                    "max": hi,
                    "metrics_id": mid,
                    "origin": kind,
                    "source_encoding": enc,
                    "n_coils_per_half_period": row["n_coils"],
                    "n_field_periods": row["n_field_periods"],
                    "row_group": rg_i,
                    "row_in_group": k,
                    "global_row": grow,
                }
            )
        del doc, row
    return stats


def index_row(rec, data_root):
    rel = os.path.join("samples", DATASET_ID, rec["series_id"], rec["file_name"])
    payload = rec["payload"]
    return {
        "dataset_id": DATASET_ID,
        "series_id": rec["series_id"],
        "sample_path": rel,
        "numeric_kind": "float",
        "bit_width": 64,
        "float_format": "ieee754",
        "endianness": "little",
        "element_size_bytes": 8,
        "sample_size_bytes": len(payload),
        "value_count": len(payload) // 8,
        "shape": rec["shape"],
        "min": rec["min"],
        "max": rec["max"],
        "sha256": hashlib.sha256(payload).hexdigest(),
        "origin": rec["origin"],
        "source_encoding": rec["source_encoding"],
        "metrics_id": rec["metrics_id"],
        "n_coils_per_half_period": rec["n_coils_per_half_period"],
        "n_field_periods": rec["n_field_periods"],
        "source_file": METRICS_FILE,
        "row_group": rec["row_group"],
        "row_in_group": rec["row_in_group"],
        "global_row": rec["global_row"],
    }


# --------------------------------------------------------------- manifest ---


def manifest_series(path):
    """Minimal parser for [[series]] id / sample_count / total_size_bytes (tomllib if present)."""
    try:
        import tomllib

        with open(path, "rb") as fh:
            m = tomllib.load(fh)
        return {s["id"]: s for s in m.get("series", [])}
    except ImportError:
        pass
    out = {}
    cur = None
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if line == "[[series]]":
            cur = {}
            continue
        if cur is None or "=" not in line:
            continue
        k, v = (x.strip() for x in line.split("=", 1))
        if k == "id":
            cur["id"] = v.strip('"')
            out[cur["id"]] = cur
        elif k in ("sample_count", "total_size_bytes"):
            cur[k] = int(v)
    return out


# ------------------------------------------------------------------- main ---


def cmd_build(args):
    t0 = time.time()
    data_root = args.data_root
    sample_root = os.path.join(data_root, "samples", DATASET_ID)
    os.makedirs(sample_root, exist_ok=True)
    for name in os.listdir(sample_root):  # also clears series dropped from earlier builds
        d = os.path.join(sample_root, name)
        if os.path.isdir(d):
            for f in os.listdir(d):
                if f.endswith(".bin"):
                    os.remove(os.path.join(d, f))
            if name not in SERIES.values() and not os.listdir(d):
                os.rmdir(d)
    for sid in SERIES.values():
        os.makedirs(os.path.join(sample_root, sid), exist_ok=True)
    os.makedirs(os.path.dirname(args.index), exist_ok=True)
    os.makedirs(os.path.dirname(args.stats), exist_ok=True)
    totals = {sid: [0, 0] for sid in SERIES.values()}
    tmp_index = args.index + ".tmp"
    with open(tmp_index, "w", encoding="utf-8") as idx:

        def on_sample(rec):
            out = os.path.join(sample_root, rec["series_id"], rec["file_name"])
            with open(out, "wb") as fh:
                fh.write(rec["payload"])
            idx.write(json.dumps(index_row(rec, data_root), sort_keys=True) + "\n")
            totals[rec["series_id"]][0] += 1
            totals[rec["series_id"]][1] += len(rec["payload"])

        stats = derive(args.downloads, on_sample)
    os.replace(tmp_index, args.index)
    stats["series"] = {sid: {"sample_count": c, "total_size_bytes": b} for sid, (c, b) in totals.items()}
    stats["elapsed_s"] = round(time.time() - t0, 1)
    with open(args.stats, "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, indent=2, sort_keys=True))
    for sid, (c, b) in totals.items():
        if c < MIN_SAMPLES_PER_SERIES:
            raise SystemExit(f"series {sid}: only {c} samples")
    mseries = manifest_series(args.manifest)
    for sid, (c, b) in totals.items():
        m = mseries.get(sid, {})
        if m.get("sample_count") != c or m.get("total_size_bytes") != b:
            print(f"NOTE manifest {sid}: sample_count={m.get('sample_count')} total_size_bytes={m.get('total_size_bytes')}"
                  f" vs realized {c} / {b} (verify.sh requires a match)")
    print(f"build ok samples={sum(c for c, _ in totals.values())} bytes={sum(b for _, b in totals.values())}")


def cmd_verify(args):
    t0 = time.time()
    data_root = args.data_root
    rows = {}
    with open(args.index, encoding="utf-8") as fh:
        for n, line in enumerate(fh, 1):
            r = json.loads(line)
            if r["sample_path"] in rows:
                raise SystemExit(f"index line {n}: duplicate sample_path")
            rows[r["sample_path"]] = r
    # no stray series directories; every sample file on disk must be indexed
    stray = set(os.listdir(os.path.join(data_root, "samples", DATASET_ID))) - set(SERIES.values())
    if stray:
        raise SystemExit(f"unexpected entries in the sample root: {sorted(stray)}")
    for sid in SERIES.values():
        d = os.path.join(data_root, "samples", DATASET_ID, sid)
        for f in os.listdir(d):
            rel = os.path.join("samples", DATASET_ID, sid, f)
            if rel not in rows:
                raise SystemExit(f"unindexed sample file {rel}")
    remaining = set(rows)
    totals = {sid: [0, 0] for sid in SERIES.values()}
    hashes = {sid: set() for sid in SERIES.values()}
    checked = [0]

    def on_sample(rec):
        exp = index_row(rec, data_root)
        rel = exp["sample_path"]
        got = rows.get(rel)
        if got is None:
            raise SystemExit(f"re-derived sample missing from index: {rel}")
        for key, val in exp.items():
            if got.get(key) != val:
                raise SystemExit(f"{rel}: index field {key} {got.get(key)!r} != re-derived {val!r}")
        with open(os.path.join(data_root, rel), "rb") as fh:
            disk = fh.read()
        if disk != rec["payload"]:
            raise SystemExit(f"{rel}: stored bytes differ from the re-derived .npy payload")
        # independent recomputation from the stored file
        vals = array("d")
        vals.frombytes(disk)
        if sys.byteorder != "little":
            vals.byteswap()
        if any(not math.isfinite(v) for v in vals):
            raise SystemExit(f"{rel}: non-finite value on disk")
        lo, hi = min(vals), max(vals)
        if lo == hi:
            raise SystemExit(f"{rel}: constant sample")
        if lo != got["min"] or hi != got["max"]:
            raise SystemExit(f"{rel}: min/max mismatch")
        if "field_error" in rec["series_id"] and lo < 0:
            raise SystemExit(f"{rel}: negative field error")
        if len(set(vals)) < len(vals) // 2:
            raise SystemExit(f"{rel}: degenerate sample ({len(set(vals))} distinct of {len(vals)})")
        sha = hashlib.sha256(disk).hexdigest()
        if sha in hashes[rec["series_id"]]:
            raise SystemExit(f"{rel}: duplicate sample content")
        hashes[rec["series_id"]].add(sha)
        remaining.discard(rel)
        totals[rec["series_id"]][0] += 1
        totals[rec["series_id"]][1] += len(disk)
        checked[0] += 1

    stats = derive(args.downloads, on_sample)
    if remaining:
        raise SystemExit(f"{len(remaining)} indexed samples were not re-derived, e.g. {sorted(remaining)[:3]}")
    with open(args.stats, encoding="utf-8") as fh:
        built = json.load(fh)
    for key in ("metrics_rows", "accepted_coilsets", "accepted_source_encoding", "rejected", "results_metrics_ids_total", "n_field_periods"):
        if built.get(key) != stats[key]:
            raise SystemExit(f"ingest stats {key}: build {built.get(key)!r} != verify {stats[key]!r}")
    mseries = manifest_series(args.manifest)
    if set(mseries) != set(SERIES.values()):
        raise SystemExit(f"manifest series {sorted(mseries)} != {sorted(SERIES.values())}")
    for sid, (c, b) in totals.items():
        m = mseries[sid]
        if c < MIN_SAMPLES_PER_SERIES:
            raise SystemExit(f"series {sid}: only {c} samples")
        if m.get("sample_count") != c or m.get("total_size_bytes") != b:
            raise SystemExit(
                f"manifest {sid}: sample_count={m.get('sample_count')} total_size_bytes={m.get('total_size_bytes')}"
                f" != realized {c} / {b}"
            )
    total_bytes = sum(b for _, b in totals.values())
    if total_bytes > 1_000_000_000:
        raise SystemExit(f"primary bytes {total_bytes} exceed 1 GB cap")
    for sid, (c, b) in totals.items():
        print(f"series {sid}: samples={c} bytes={b}")
    print(f"verify ok samples={checked[0]} bytes={total_bytes} elapsed_s={time.time() - t0:.1f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify"])
    ap.add_argument("--downloads", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest", required=True)
    args = ap.parse_args()
    if args.command == "build":
        cmd_build(args)
    else:
        cmd_verify(args)


if __name__ == "__main__":
    main()
