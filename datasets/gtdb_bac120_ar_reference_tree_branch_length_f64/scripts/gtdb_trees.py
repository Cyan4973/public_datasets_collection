"""Build / verify GTDB reference-tree branch-length samples (float64 LE).

Commands:
  check-downloads  structural Newick validation of every pinned tree
  build            emit one float64 sample per tree + samples.jsonl + stats
  verify           independent re-derivation (regex extraction, separate
                   node accounting, Decimal lattice test) and full checks
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import struct
import sys
from array import array
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import newick_lengths as nl  # noqa: E402
import trees as T  # noqa: E402

RECIPE_DIR = Path(__file__).resolve().parent.parent


def tree_path(data_root: Path, rdir: str, file_name: str) -> Path:
    return data_root / "downloads" / T.DATASET_ID / T.release_dir_name(rdir) / file_name


def read_text(p: Path) -> str:
    return p.read_bytes().decode("ascii", errors="strict")


def f64_le_bytes(values) -> bytes:
    a = array("d", values)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def stored_minmax(values):
    # float64 storage is exact, so source doubles are the stored values.
    return min(values), max(values)


def regime_stats(tokens, values):
    n = len(values)
    lat = nl.lattice_fraction(values)
    nonzero = [v for v in values if v != 0.0]
    fine = sum(1 for v in nonzero if round(v / nl.LATTICE_STEP) % 10 != 0) / max(1, len(nonzero))
    rt = sum(1 for t, v in zip(tokens, values) if nl.repr_roundtrip_ok(t, v)) / n
    drift = sum(1 for t in tokens if "." in t and len(t.split(".", 1)[1]) > 5) / n
    return {"lattice_fraction": lat, "fine_fraction": fine, "token_repr_roundtrip_fraction": rt,
            "long_token_fraction": drift}


def assert_regime(name, st, n_edges, n_distinct):
    errs = []
    if st["lattice_fraction"] < T.LATTICE_MIN_FRACTION:
        errs.append(f"lattice_fraction {st['lattice_fraction']:.4f} < {T.LATTICE_MIN_FRACTION}")
    if st["fine_fraction"] < T.FINE_MIN_FRACTION:
        errs.append(f"fine_fraction {st['fine_fraction']:.4f} < {T.FINE_MIN_FRACTION}")
    if st["token_repr_roundtrip_fraction"] < T.ROUNDTRIP_MIN_FRACTION:
        errs.append(f"repr roundtrip {st['token_repr_roundtrip_fraction']:.4f} < {T.ROUNDTRIP_MIN_FRACTION}")
    if n_edges < T.MIN_EDGES:
        errs.append(f"edges {n_edges} < {T.MIN_EDGES}")
    if n_distinct < T.MIN_DISTINCT:
        errs.append(f"distinct {n_distinct} < {T.MIN_DISTINCT}")
    if errs:
        raise SystemExit(f"FATAL regime check failed for {name}: " + "; ".join(errs))


def cmd_check_downloads(args):
    data_root = Path(args.data_root)
    for series, f, rdir, _m, size, _md5, _g in T.TREES:
        p = tree_path(data_root, rdir, f)
        text = read_text(p)
        toks, info = nl.tokenize(text)
        vals = nl.parse_values(toks)
        print(f"newick_ok {f} edges={info['edges']} leaves={info['leaves']} "
              f"internal={info['internal_nodes']} max={max(vals):.5f}")


def cmd_build(args):
    data_root = Path(args.data_root)
    samples_root = data_root / "samples" / T.DATASET_ID
    index_path = data_root / "index" / T.DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / T.DATASET_ID / "build_stats.json"
    if samples_root.exists():
        shutil.rmtree(samples_root)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    rows, per_tree, series_tot = [], [], {}
    for series, f, rdir, _m, size, md5, gen in T.TREES:
        p = tree_path(data_root, rdir, f)
        raw = p.read_bytes()
        if len(raw) != size or hashlib.md5(raw).hexdigest() != md5:
            raise SystemExit(f"FATAL: {p} does not match pinned size/md5")
        text = raw.decode("ascii", errors="strict")
        toks, info = nl.tokenize(text)
        vals = nl.parse_values(toks)
        for v in vals:
            if float(repr(v)) != v:
                raise SystemExit(f"FATAL: repr round-trip failed for {v!r} in {f}")
        st = regime_stats(toks, vals)
        distinct = len(set(vals))
        assert_regime(f, st, len(vals), distinct)
        payload = f64_le_bytes(vals)
        out_dir = samples_root / series
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / T.sample_name(f)
        out.write_bytes(payload)
        lo, hi = stored_minmax(vals)
        row = {
            "dataset_id": T.DATASET_ID,
            "series_id": series,
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "source_file": f"{rdir}/{f}",
            "source_md5": md5,
            "source_sha256": hashlib.sha256(raw).hexdigest(),
            "release": T.release_dir_name(rdir),
            "generator": gen,
            "leaves": info["leaves"],
            "internal_nodes": info["internal_nodes"],
            "distinct_values": distinct,
            "min": lo,
            "max": hi,
            "sha256": hashlib.sha256(payload).hexdigest(),
            **{k: round(v, 6) for k, v in st.items()},
        }
        rows.append(row)
        per_tree.append(row)
        t = series_tot.setdefault(series, {"sample_count": 0, "total_size_bytes": 0, "value_count": 0})
        t["sample_count"] += 1
        t["total_size_bytes"] += len(payload)
        t["value_count"] += len(vals)
        print(f"sample {series}/{out.name} values={len(vals)} distinct={distinct} "
              f"lat={st['lattice_fraction']:.4f} fine={st['fine_fraction']:.3f} "
              f"long={st['long_token_fraction']:.3f} min={lo} max={hi}")
    with index_path.open("w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": T.DATASET_ID, "series": series_tot,
             "sample_count": len(rows),
             "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
             "value_count": sum(r["value_count"] for r in rows)}
    stats_path.write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, sort_keys=True))


# ---------------------------------------------------------------- verify

QUOTED = re.compile(r"'(?:[^']|'')*'")
COMMENT = re.compile(r"\[[^\]]*\]")
LENGTH = re.compile(r":([^,();\[\]\s:']+)")


def independent_extract(text: str):
    stripped = COMMENT.sub("", QUOTED.sub("Q", text)).strip()
    if not stripped.endswith(";") or stripped.count(";") != 1:
        raise SystemExit("FATAL verify: tree not terminated by a single ';'")
    if stripped.count("(") != stripped.count(")"):
        raise SystemExit("FATAL verify: unbalanced parentheses")
    toks = LENGTH.findall(stripped)
    # every non-root node is a child: children = commas + open parens
    expected = stripped.count(",") + stripped.count("(")
    if len(toks) != expected:
        raise SystemExit(f"FATAL verify: {len(toks)} lengths but {expected} non-root nodes")
    tail = stripped[stripped.rfind(")") + 1 : -1]
    if ":" in tail:
        raise SystemExit("FATAL verify: root carries a branch length")
    return toks


def decimal_on_lattice(v: float) -> bool:
    d = Decimal(v)
    q = d.quantize(Decimal("0.00001"))
    return d == 0 or abs(d - q) <= Decimal("1e-6") * abs(d)


def cmd_verify(args):
    import tomllib

    data_root = Path(args.data_root)
    samples_root = data_root / "samples" / T.DATASET_ID
    index_path = data_root / "index" / T.DATASET_ID / "samples.jsonl"
    manifest = tomllib.loads((RECIPE_DIR / "manifest.toml").read_text())
    rows = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    if len(rows) != len(T.TREES):
        raise SystemExit(f"FATAL verify: index has {len(rows)} rows, expected {len(T.TREES)}")
    seen_files = set()
    tot = {}
    required = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
                "element_size_bytes", "sample_size_bytes", "value_count"]
    for row, (series, f, rdir, _m, size, md5, _g) in zip(rows, T.TREES):
        for k in required:
            if k not in row:
                raise SystemExit(f"FATAL verify: index row missing {k}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"], row.get("float_format")) != (
                T.DATASET_ID, series, "float", 64, "little", 8, "ieee754"):
            raise SystemExit(f"FATAL verify: bad index metadata for {f}")
        sp = data_root / row["sample_path"]
        expected_sp = samples_root / series / T.sample_name(f)
        if sp.resolve() != expected_sp.resolve():
            raise SystemExit(f"FATAL verify: unexpected sample path {row['sample_path']}")
        seen_files.add(sp.resolve())
        payload = sp.read_bytes()
        if len(payload) != row["sample_size_bytes"] or len(payload) != 8 * row["value_count"]:
            raise SystemExit(f"FATAL verify: size mismatch for {sp}")
        if hashlib.sha256(payload).hexdigest() != row["sha256"]:
            raise SystemExit(f"FATAL verify: sha256 mismatch for {sp}")
        stored = struct.unpack(f"<{row['value_count']}d", payload)

        raw = tree_path(data_root, rdir, f).read_bytes()
        if len(raw) != size or hashlib.md5(raw).hexdigest() != md5:
            raise SystemExit(f"FATAL verify: source {f} does not match pinned size/md5")
        toks = independent_extract(raw.decode("ascii", errors="strict"))
        if len(toks) != len(stored):
            raise SystemExit(f"FATAL verify: {f} has {len(toks)} lengths, sample has {len(stored)}")
        for i, (t, s) in enumerate(zip(toks, stored)):
            v = float(t)
            if struct.pack("<d", v) != struct.pack("<d", s):
                raise SystemExit(f"FATAL verify: value {i} of {f}: source {t!r} != stored {s!r}")
            if not math.isfinite(s) or s < 0.0:
                raise SystemExit(f"FATAL verify: invalid stored value {s!r} in {f}")
        n = len(stored)
        lat = sum(1 for s in stored if decimal_on_lattice(s)) / n
        nz = [s for s in stored if s != 0.0]
        fine = sum(1 for s in nz if int(Decimal(s).quantize(Decimal("0.00001")).as_tuple().digits[-1]) != 0) / len(nz)
        rt = sum(1 for t, s in zip(toks, stored) if repr(s) == t) / n
        distinct = len(set(stored))
        if lat < T.LATTICE_MIN_FRACTION or fine < T.FINE_MIN_FRACTION or rt < T.ROUNDTRIP_MIN_FRACTION:
            raise SystemExit(f"FATAL verify: regime check failed for {f}: lat={lat} fine={fine} rt={rt}")
        if n < T.MIN_EDGES or distinct < T.MIN_DISTINCT or min(stored) == max(stored):
            raise SystemExit(f"FATAL verify: degenerate sample {f}: n={n} distinct={distinct}")
        if min(stored) != row["min"] or max(stored) != row["max"]:
            raise SystemExit(f"FATAL verify: min/max mismatch for {f}")
        t = tot.setdefault(series, [0, 0])
        t[0] += 1
        t[1] += len(payload)
        print(f"verified {series}/{sp.name} values={n} distinct={distinct} lat={lat:.4f} fine={fine:.3f} rt={rt:.4f}")
    on_disk = {p.resolve() for p in samples_root.rglob("*") if p.is_file()}
    if on_disk != seen_files:
        raise SystemExit(f"FATAL verify: stray or missing sample files: {sorted(map(str, on_disk ^ seen_files))}")
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(tot):
        raise SystemExit(f"FATAL verify: manifest series {sorted(mseries)} != built {sorted(tot)}")
    for sid, (cnt, nbytes) in tot.items():
        m = mseries[sid]
        if m["sample_count"] != cnt or m["total_size_bytes"] != nbytes:
            raise SystemExit(f"FATAL verify: manifest {sid} declares {m['sample_count']}/{m['total_size_bytes']}, "
                             f"built {cnt}/{nbytes}")
    print(f"verify_ok series={ {k: v for k, v in tot.items()} }")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["check-downloads", "build", "verify"])
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    {"check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify}[args.command](args)


if __name__ == "__main__":
    main()
