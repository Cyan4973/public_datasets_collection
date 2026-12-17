#!/usr/bin/env python3
"""Pure-stdlib NPY reader, validator, builder and verifier for the IBL
Brain-Wide Map _ibl_wheel.position float64 vectors.

Subcommands
  selftest        synthetic NPY round-trip and negative tests
  check-download  structural validation of one downloaded NPY file
  build           validate every pinned session, apply the lattice/step rule,
                  copy the float64 payload verbatim, write samples.jsonl
  verify          independent re-derivation and byte comparison

The payload bytes are never re-encoded: the sample file is exactly the NPY
data section (little-endian IEEE-754 binary64), so signed zeros and every
bit pattern survive unchanged.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import os
import re
import struct
import sys
import tempfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "ibl_bwm_wheel_encoder_position_rad_f64"
SERIES_ID = "wheel_position_rad_f64"
TICKS_PER_REV = 4096  # 1024 PPR encoder, X4 quadrature decoding
Q = 2.0 * math.pi / TICKS_PER_REV
LATTICE_TOL_TICKS = 1e-6
MIN_ON_LATTICE = 0.999
MIN_UNIT_STEPS = 0.99
MAX_ODD_STEPS = 0.01  # steps of 0 ticks or |step| > 1 tick
MIN_VALUES = 1000
MIN_KEPT_FRACTION = 0.75
NEG_ZERO = struct.pack("<d", -0.0)
assert sys.byteorder == "little", "this script assumes a little-endian host"


# ---------------------------------------------------------------- NPY parsing
def parse_npy_header(blob: bytes) -> tuple[int, int]:
    """Return (data_offset, n_values) for a 1-D C-order '<f8' NPY v1/v2/v3."""
    if len(blob) < 10 or blob[:6] != b"\x93NUMPY":
        raise ValueError("bad NPY magic")
    major, minor = blob[6], blob[7]
    if major == 1:
        (hlen,) = struct.unpack_from("<H", blob, 8)
        start = 10
    elif major in (2, 3):
        (hlen,) = struct.unpack_from("<I", blob, 8)
        start = 12
    else:
        raise ValueError(f"unsupported NPY version {major}.{minor}")
    offset = start + hlen
    if len(blob) < offset:
        raise ValueError("truncated NPY header")
    header = blob[start:offset].decode("latin1" if major < 3 else "utf8")
    meta = ast.literal_eval(header.strip())
    if not isinstance(meta, dict) or set(meta) != {"descr", "fortran_order", "shape"}:
        raise ValueError(f"unexpected NPY header {header!r}")
    if meta["descr"] != "<f8":
        raise ValueError(f"dtype {meta['descr']!r} is not '<f8'")
    if meta["fortran_order"] is not False:
        raise ValueError("fortran_order must be False")
    shape = meta["shape"]
    if not (isinstance(shape, tuple) and len(shape) == 1 and isinstance(shape[0], int)):
        raise ValueError(f"shape {shape!r} is not 1-D")
    if offset % 16 != 0:
        raise ValueError(f"NPY data offset {offset} not 16-byte aligned")
    return offset, shape[0]


def parse_npy_header_regex(blob: bytes) -> tuple[int, int]:
    """Independent header parser used by verify (regex instead of literal_eval)."""
    m = re.match(rb"\x93NUMPY\x01\x00(..)", blob[:10], re.S)
    if not m:
        raise ValueError("verify: expected NPY v1.0")
    hlen = m.group(1)[0] | (m.group(1)[1] << 8)
    header = blob[10:10 + hlen].decode("latin1")
    if not re.fullmatch(r"\{'descr': '<f8', 'fortran_order': False, 'shape': \((\d+),\), \}\s*\n", header):
        raise ValueError(f"verify: unexpected header {header!r}")
    n = int(re.search(r"\((\d+),\)", header).group(1))
    return 10 + hlen, n


def read_npy(path: Path, size: int | None = None) -> tuple[bytes, int]:
    blob = path.read_bytes()
    if size is not None and len(blob) != size:
        raise ValueError(f"{path.name}: size {len(blob)} != pinned {size}")
    offset, n = parse_npy_header(blob)
    payload = blob[offset:]
    if len(payload) != 8 * n:
        raise ValueError(f"{path.name}: payload {len(payload)} bytes != 8 x {n}")
    return payload, n


# ---------------------------------------------------------------- analysis
def analyse(payload: bytes) -> dict:
    vals = array("d")
    vals.frombytes(payload)
    n = len(vals)
    if not all(map(math.isfinite, vals)):
        bad = sum(1 for v in vals if not math.isfinite(v))
        return {"values": n, "nonfinite": bad, "pass": False, "reason": f"{bad} non-finite values"}
    inv_q = 1.0 / Q
    ticks = [round(v * inv_q) for v in vals]
    off = sum(1 for v, k in zip(vals, ticks) if abs(v * inv_q - k) > LATTICE_TOL_TICKS)
    steps = Counter(b - a for a, b in zip(ticks, ticks[1:]))
    nsteps = n - 1
    unit = steps.get(1, 0) + steps.get(-1, 0)
    odd = nsteps - unit
    f32 = array("f", vals)
    f32_exact = sum(map(float.__eq__, vals, array("d", f32)))
    integral = sum(1 for v in vals if v == int(v))
    neg_zero = sum(1 for i in range(0, len(payload), 8) if payload[i:i + 8] == NEG_ZERO)
    distinct = len(set(ticks))
    st = {
        "values": n,
        "nonfinite": 0,
        "off_lattice": off,
        "on_lattice_fraction": (n - off) / n if n else 0.0,
        "steps": nsteps,
        "unit_steps": unit,
        "unit_step_fraction": unit / nsteps if nsteps else 0.0,
        "zero_steps": steps.get(0, 0),
        "big_steps": odd - steps.get(0, 0),
        "odd_step_fraction": odd / nsteps if nsteps else 1.0,
        "max_abs_step_ticks": max((abs(s) for s in steps), default=0),
        "min_ticks": min(ticks) if ticks else 0,
        "max_ticks": max(ticks) if ticks else 0,
        "distinct_ticks": distinct,
        "f32_exact_values": f32_exact,
        "f32_exact_fraction": f32_exact / n if n else 0.0,
        "integral_values": integral,
        "negative_zero_values": neg_zero,
        "min": min(vals) if n else 0.0,
        "max": max(vals) if n else 0.0,
    }
    reasons = []
    if n < MIN_VALUES:
        reasons.append(f"only {n} values")
    if st["on_lattice_fraction"] < MIN_ON_LATTICE:
        reasons.append(f"on-lattice fraction {st['on_lattice_fraction']:.6f} < {MIN_ON_LATTICE}")
    if st["unit_step_fraction"] < MIN_UNIT_STEPS:
        reasons.append(f"unit-step fraction {st['unit_step_fraction']:.6f} < {MIN_UNIT_STEPS}")
    if st["odd_step_fraction"] >= MAX_ODD_STEPS:
        reasons.append(f"zero/large-step fraction {st['odd_step_fraction']:.6f} >= {MAX_ODD_STEPS}")
    if distinct < 2:
        reasons.append("constant series")
    st["pass"] = not reasons
    st["reason"] = "; ".join(reasons)
    return st


def sample_name(row: dict) -> str:
    return f"{row['lab']}_{row['subject']}_{row['date']}_{row['number']}.bin"


def load_sources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    for r in rows:
        r["size_bytes"] = int(r["size_bytes"])
    return rows


def local_file(downloads: Path, row: dict) -> Path:
    return downloads / "npy" / Path(row["key"]).relative_to("data")


# ---------------------------------------------------------------- commands
def cmd_check_download(args) -> int:
    payload, n = read_npy(Path(args.file), args.size)
    vals = array("d")
    vals.frombytes(payload)
    if not all(map(math.isfinite, vals)):
        raise SystemExit(f"{args.file}: non-finite values")
    if n < MIN_VALUES:
        raise SystemExit(f"{args.file}: only {n} values")
    print(f"ok values={n}")
    return 0


def cmd_build(args) -> int:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.bin"):
        old.unlink()
    index_rows, kept, dropped = [], [], []
    for row in rows:
        path = local_file(downloads, row)
        payload, n = read_npy(path, row["size_bytes"])
        st = analyse(payload)
        rec = {k: row[k] for k in ("order", "lab", "subject", "date", "number", "key", "etag")}
        rec.update({k: v for k, v in st.items() if k not in ("min", "max")})
        if not st["pass"]:
            dropped.append(rec)
            print(f"DROP {row['key']}: {st['reason']}")
            continue
        name = sample_name(row)
        out = out_dir / name
        tmp = out.with_suffix(".part")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        sha = hashlib.sha256(payload).hexdigest()
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "endianness": "little",
            "float_format": "ieee754",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "sha256": sha,
            "min": st["min"],
            "max": st["max"],
            "lab": row["lab"],
            "subject": row["subject"],
            "session_date": row["date"],
            "session_number": row["number"],
            "source_key": row["key"],
            "source_etag": row["etag"],
            "min_ticks": st["min_ticks"],
            "max_ticks": st["max_ticks"],
            "unit_step_fraction": round(st["unit_step_fraction"], 9),
            "f32_exact_fraction": round(st["f32_exact_fraction"], 9),
            "negative_zero_values": st["negative_zero_values"],
        })
        kept.append(rec)
        print(f"KEEP {name} values={n} unit_steps={st['unit_step_fraction']:.6f} "
              f"f32_exact={st['f32_exact_fraction']:.6f} ticks=[{st['min_ticks']},{st['max_ticks']}]")
    if len(kept) < MIN_KEPT_FRACTION * len(rows):
        raise SystemExit(f"only {len(kept)}/{len(rows)} sessions passed the lattice/step rule")
    labs = Counter(r["lab"] for r in kept)
    index = Path(args.index)
    index.parent.mkdir(parents=True, exist_ok=True)
    with open(index.with_suffix(".part"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(index.with_suffix(".part"), index)
    total_values = sum(r["value_count"] for r in index_rows)
    total_f32 = sum(r["f32_exact_values"] for r in kept)
    total_integral = sum(r["integral_values"] for r in kept)
    summary = {
        "dataset_id": DATASET_ID,
        "selected_sessions": len(rows),
        "kept_sessions": len(kept),
        "dropped_sessions": len(dropped),
        "labs": dict(sorted(labs.items())),
        "total_values": total_values,
        "total_bytes": 8 * total_values,
        "f32_exact_fraction": total_f32 / total_values,
        "integral_fraction": total_integral / total_values,
        "negative_zero_values": sum(r["negative_zero_values"] for r in kept),
        "kept": kept,
        "dropped": dropped,
    }
    stats = Path(args.stats)
    stats.parent.mkdir(parents=True, exist_ok=True)
    stats.write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"kept={len(kept)} dropped={len(dropped)} labs={len(labs)} values={total_values} "
          f"bytes={8 * total_values} f32_exact={summary['f32_exact_fraction']:.6f} "
          f"integral={summary['integral_fraction']:.6f}")
    return 0


def toml_series_totals(manifest: Path) -> tuple[int, int]:
    text = manifest.read_text(encoding="utf-8")
    block = text.split("[[series]]", 1)[1]
    sc = int(re.search(r"^sample_count\s*=\s*(\d+)", block, re.M).group(1))
    tb = int(re.search(r"^total_size_bytes\s*=\s*(\d+)", block, re.M).group(1))
    return sc, tb


def cmd_verify(args) -> int:
    rows = load_sources(Path(args.sources))
    downloads = Path(args.downloads)
    data_root = Path(args.data_root)
    index_rows = [json.loads(ln) for ln in Path(args.index).read_text(encoding="utf-8").splitlines() if ln]
    by_path = {r["sample_path"]: r for r in index_rows}
    if len(by_path) != len(index_rows):
        raise SystemExit("duplicate sample_path in index")
    stats = json.loads(Path(args.stats).read_text(encoding="utf-8"))
    out_dir = Path(args.samples_dir) / SERIES_ID
    expected_paths, seen_sha, errors = set(), set(), []
    dropped_keys = []
    for row in rows:
        blob = local_file(downloads, row).read_bytes()
        if len(blob) != row["size_bytes"]:
            raise SystemExit(f"size mismatch {row['key']}")
        offset, n = parse_npy_header_regex(blob)
        payload = blob[offset:]
        if len(payload) != 8 * n:
            raise SystemExit(f"payload mismatch {row['key']}")
        # independent re-derivation of the lattice / step rule via struct
        vals = struct.unpack(f"<{n}d", payload)
        if any(v != v or v in (math.inf, -math.inf) for v in vals):
            ok = False
        else:
            k = [math.floor(v / Q + 0.5) for v in vals]
            on = sum(1 for v, t in zip(vals, k) if abs(v / Q - t) <= LATTICE_TOL_TICKS) / n
            d = [b - a for a, b in zip(k, k[1:])]
            unit = sum(1 for s in d if s == 1 or s == -1) / len(d)
            odd = sum(1 for s in d if s == 0 or abs(s) > 1) / len(d)
            ok = (n >= MIN_VALUES and on >= MIN_ON_LATTICE and unit >= MIN_UNIT_STEPS
                  and odd < MAX_ODD_STEPS and len(set(k)) > 1)
        rel = str((out_dir / sample_name(row)).relative_to(data_root))
        if not ok:
            dropped_keys.append(row["key"])
            if rel in by_path or (data_root / rel).exists():
                errors.append(f"failing session was emitted: {row['key']}")
            continue
        expected_paths.add(rel)
        r = by_path.get(rel)
        if r is None:
            errors.append(f"missing index row for {rel}")
            continue
        sample = (data_root / rel).read_bytes()
        if sample != payload:
            errors.append(f"sample bytes differ from NPY payload: {rel}")
        sha = hashlib.sha256(sample).hexdigest()
        if sha in seen_sha:
            errors.append(f"duplicate sample content: {rel}")
        seen_sha.add(sha)
        lo, hi = min(vals), max(vals)
        if lo == hi:
            errors.append(f"constant sample {rel}")
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 64, "endianness": "little", "float_format": "ieee754",
            "element_size_bytes": 8, "sample_size_bytes": len(sample), "value_count": n,
            "sha256": sha, "source_key": row["key"], "source_etag": row["etag"],
        }
        for key, want in checks.items():
            if r.get(key) != want:
                errors.append(f"{rel}: index {key}={r.get(key)!r} expected {want!r}")
        if struct.pack("<d", r["min"]) != struct.pack("<d", lo) and r["min"] != lo:
            errors.append(f"{rel}: min {r['min']} != {lo}")
        if struct.pack("<d", r["max"]) != struct.pack("<d", hi) and r["max"] != hi:
            errors.append(f"{rel}: max {r['max']} != {hi}")
    if set(by_path) != expected_paths:
        errors.append(f"index paths differ: extra={sorted(set(by_path) - expected_paths)[:3]} "
                      f"missing={sorted(expected_paths - set(by_path))[:3]}")
    on_disk = {str(p.relative_to(data_root)) for p in out_dir.glob("*")}
    if on_disk != expected_paths:
        errors.append(f"sample dir differs from expected: extra={sorted(on_disk - expected_paths)[:3]}")
    if sorted(dropped_keys) != sorted(d["key"] for d in stats["dropped"]):
        errors.append("dropped-session set differs from build stats")
    sc, tb = toml_series_totals(Path(args.manifest))
    total = sum(r["sample_size_bytes"] for r in index_rows)
    if sc != len(index_rows) or tb != total:
        errors.append(f"manifest sample_count/total_size_bytes {sc}/{tb} != realized {len(index_rows)}/{total}")
    if len({r["lab"] for r in index_rows}) < 10:
        errors.append("fewer than 10 labs realized")
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print(f"verify ok samples={len(index_rows)} bytes={total} dropped={len(dropped_keys)}")
    return 0


# ---------------------------------------------------------------- selftest
def make_npy(values: list[float], descr: str = "<f8", shape=None, fortran=False) -> bytes:
    shape = (len(values),) if shape is None else shape
    header = "{'descr': '%s', 'fortran_order': %s, 'shape': %r, }" % (descr, fortran, shape)
    pad = 64 - (10 + len(header) + 1) % 64
    header = header + " " * pad + "\n"
    fmt = {"<f8": "d", "<f4": "f"}[descr]
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header.encode() + struct.pack(
        f"<{len(values)}{fmt}", *values)


def cmd_selftest(_args) -> int:
    import random
    rnd = random.Random(7)
    k, ticks = 0, []
    for i in range(5000):
        k += rnd.choice((-1, 1))
        ticks.append(k)
    vals = [t * Q for t in ticks]
    vals[0], vals[1], vals[2] = -Q, -0.0, -Q  # signed-zero alternation like real sessions
    blob = make_npy(vals)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "x.npy"
        p.write_bytes(blob)
        payload, n = read_npy(p, len(blob))
        assert n == 5000 and payload == struct.pack("<5000d", *vals)
        assert parse_npy_header_regex(blob) == parse_npy_header(blob)
        st = analyse(payload)
        assert st["pass"], st
        assert st["negative_zero_values"] == 1, st
        assert st["unit_step_fraction"] == 1.0
        assert payload[8:16] == NEG_ZERO
        # alternative computation order (k/4096*2pi) still lies on the lattice
        alt = [t / TICKS_PER_REV * 2 * math.pi for t in ticks]
        assert analyse(struct.pack(f"<{n}d", *alt))["pass"]
        # off-lattice (X1 decoding = 4x coarser is still on lattice but steps of 4)
        x1 = [4 * t * Q for t in ticks]
        assert not analyse(struct.pack(f"<{n}d", *x1))["pass"]
        # resampled / interpolated values fail the lattice test
        interp = [v + 0.3 * Q * (i % 2) for i, v in enumerate(vals)]
        assert not analyse(struct.pack(f"<{n}d", *interp))["pass"]
        # too many zero steps
        rep = [v for v in vals for _ in (0, 1)]
        assert not analyse(struct.pack(f"<{len(rep)}d", *rep))["pass"]
        # nonfinite
        bad = list(vals); bad[10] = math.nan
        assert not analyse(struct.pack(f"<{n}d", *bad))["pass"]
        for wrong in (make_npy(vals[:100], "<f4"), make_npy(vals[:100], fortran=True),
                      make_npy(vals[:100], shape=(10, 10)), blob[:-8], b"NOTNPY" + blob[6:]):
            q = Path(td) / "bad.npy"
            q.write_bytes(wrong)
            try:
                read_npy(q)
            except (ValueError, SyntaxError):
                pass
            else:
                raise AssertionError("invalid NPY accepted")
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    c = sub.add_parser("check-download")
    c.add_argument("--file", required=True)
    c.add_argument("--size", type=int, required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        for opt in ("--sources", "--downloads", "--data-root", "--samples-dir", "--index", "--stats"):
            b.add_argument(opt, required=True)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    args = ap.parse_args()
    return {"selftest": cmd_selftest, "check-download": cmd_check_download,
            "build": cmd_build, "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
