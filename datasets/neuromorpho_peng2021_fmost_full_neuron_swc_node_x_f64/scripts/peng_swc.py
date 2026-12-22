#!/usr/bin/env python3
"""NeuroMorpho.Org Peng et al. 2021 fMOST full-neuron SWC -> float64 node-X samples.

Pure standard library. Subcommands:

  selftest            synthetic parser / filter / serializer self-test
  validate-downloads  semantic validation of every downloaded SWC (used by download.sh)
  build               emit one little-endian float64 X sample per accepted neuron
  verify              independent re-derivation and consistency checks

Only local files under ${DATA_DIR}/downloads/<id>/ are read by build/verify.
"""

from __future__ import annotations

import argparse
import array
import hashlib
import json
import math
import os
import re
import sys
import tempfile
from pathlib import Path

DATASET_ID = "neuromorpho_peng2021_fmost_full_neuron_swc_node_x_f64"
SERIES_ID = "peng2021_fmost_full_neuron_node_x_f64"
EXPECTED_SOURCES = 1707
NAME_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")

# Homogeneity filter (one CCF 25-um voxel regime with the 0.0004 lattice).
X_MIN = 0.0
# CCF v3 25-um volume is 528 x 320 x 456 voxels, but 17 on-lattice reconstructions
# have axon tips running slightly past the atlas box (max observed x = 567.74, a
# continuous tail).  800 keeps them while still rejecting any micrometre-scaled
# file (Peng x in um would be ~1,500-14,000).
X_MAX = 800.0
LATTICE_STEP = 0.0004
LATTICE_TOL = 1e-4  # tolerance in lattice units (|x/step - round(x/step)|)
MIN_LATTICE_SHARE = 0.99
MIN_NODES = 2  # structural only: a sample must hold more than one node
MAX_TREE_DEFECTS = 20  # more topology-defective files than this means a bad payload set

# ---------------------------------------------------------------- sources


def read_sources(path: Path, expected: int = EXPECTED_SOURCES) -> list[dict]:
    rows = []
    with path.open(encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            line = line.rstrip("\n")
            if not line:
                continue
            vals = line.split("\t")
            if len(vals) < len(header):
                vals += [""] * (len(header) - len(vals))
            rows.append(dict(zip(header, vals)))
    names = [r["neuron_name"] for r in rows]
    if len(set(names)) != len(names):
        raise SystemExit("sources.tsv has duplicate neuron_name values")
    for r in rows:
        if not NAME_RE.match(r["neuron_name"]):
            raise SystemExit(f"unexpected neuron_name {r['neuron_name']!r}")
    if len(rows) != expected:
        raise SystemExit(f"sources.tsv rows={len(rows)} expected={expected}")
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- parsing (build path)


class SwcError(ValueError):
    """Malformed payload (fatal): HTML, bad columns, non-numeric or non-finite fields."""


class TreeDefect(SwcError):
    """Well-formed rows but invalid tree topology (duplicate ids, self-parent,
    dangling parent, no root). Such files are excluded whole and logged, never
    repaired; the rest of the payload is unaffected."""


def parse_swc(text: str) -> dict:
    """Parse a 7-column SWC. Returns ids, parents, x list and the raw x tokens."""
    ids: list[int] = []
    parents: list[int] = []
    xs: list[float] = []
    xtok: list[str] = []
    for lineno, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) != 7:
            raise SwcError(f"line {lineno}: expected 7 columns, got {len(parts)}")
        try:
            nid = int(parts[0])
            int(parts[1])
            x = float(parts[2])
            y = float(parts[3])
            z = float(parts[4])
            r = float(parts[5])
            par = int(parts[6])
        except ValueError as exc:
            raise SwcError(f"line {lineno}: non-numeric field ({exc})") from None
        if not all(math.isfinite(v) for v in (x, y, z, r)):
            raise SwcError(f"line {lineno}: non-finite value")
        ids.append(nid)
        parents.append(par)
        xs.append(x)
        xtok.append(parts[2])
    if not ids:
        raise SwcError("no node rows")
    idset = set(ids)
    if len(idset) != len(ids):
        raise TreeDefect("duplicate node ids")
    roots = 0
    for nid, par in zip(ids, parents):
        if par == -1:
            roots += 1
        elif par not in idset:
            raise TreeDefect(f"node {nid}: parent {par} not present")
        elif par == nid:
            raise TreeDefect(f"node {nid}: self-parent")
    if roots < 1:
        raise TreeDefect("no root (parent -1) node")
    return {"ids": ids, "parents": parents, "x": xs, "xtok": xtok, "roots": roots}


def lattice_share(xs: list[float]) -> float:
    on = 0
    for x in xs:
        k = x / LATTICE_STEP
        if abs(k - round(k)) <= LATTICE_TOL:
            on += 1
    return on / len(xs)


def classify(parsed: dict) -> tuple[bool, str, dict]:
    xs = parsed["x"]
    n = len(xs)
    xmin = min(xs)
    xmax = max(xs)
    share = lattice_share(xs)
    distinct = len(set(xs))
    stats = {
        "nodes": n,
        "roots": parsed["roots"],
        "x_min": xmin,
        "x_max": xmax,
        "x_distinct": distinct,
        "lattice_share": round(share, 6),
        "repr_roundtrip_share": round(
            sum(1 for v, t in zip(xs, parsed["xtok"]) if repr(v) == t) / n, 6
        ),
    }
    if n < MIN_NODES:
        return False, f"nodes {n} < {MIN_NODES}", stats
    if xmin < X_MIN or xmax > X_MAX:
        return False, f"x range [{xmin}, {xmax}] outside CCF voxel range [{X_MIN}, {X_MAX}]", stats
    if share < MIN_LATTICE_SHARE:
        return False, f"lattice share {share:.4f} < {MIN_LATTICE_SHARE}", stats
    if distinct < 2:
        return False, "constant x", stats
    return True, "", stats


def pack_le_f64(xs: list[float]) -> bytes:
    arr = array.array("d", xs)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tobytes()


def unpack_le_f64(raw: bytes) -> list[float]:
    if len(raw) % 8:
        raise ValueError("sample size not a multiple of 8")
    arr = array.array("d")
    arr.frombytes(raw)
    if sys.byteorder != "little":
        arr.byteswap()
    return arr.tolist()


# ---------------------------------------------------------------- parsing (verify path)

ROW_RE = re.compile(
    r"^\s*(-?\d+)\s+(-?\d+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(\S+)\s+(-?\d+)\s*$"
)


def verify_parse(text: str) -> tuple[list[float], list[int], list[int]]:
    """Independent regex-based reparse: returns x values, ids, parents."""
    xs: list[float] = []
    ids: list[int] = []
    pars: list[int] = []
    for line in text.split("\n"):
        line = line.rstrip("\r")
        if line.strip() == "" or line.lstrip().startswith("#"):
            continue
        m = ROW_RE.match(line)
        if not m:
            raise SwcError(f"verify: malformed row {line[:80]!r}")
        ids.append(int(m.group(1)))
        xs.append(float(m.group(3)))
        for g in (4, 5, 6):
            if not math.isfinite(float(m.group(g))):
                raise SwcError("verify: non-finite value")
        pars.append(int(m.group(7)))
    return xs, ids, pars


# ---------------------------------------------------------------- paths


def paths(repo_root: Path, data_dir: str) -> dict:
    base = Path(data_dir)
    if not base.is_absolute():
        base = repo_root / base
    return {
        "base": base,
        "swc": base / "downloads" / DATASET_ID / "swc",
        "dl_manifest": base / "downloads" / DATASET_ID / "download_manifest.tsv",
        "samples": base / "samples" / DATASET_ID / SERIES_ID,
        "index": base / "index" / DATASET_ID / "samples.jsonl",
        "filtered": base / "filtered" / DATASET_ID,
    }


def rel(base: Path, p: Path) -> str:
    return str(p.relative_to(base))


# ---------------------------------------------------------------- commands


def cmd_validate_downloads(args) -> int:
    p = paths(Path(args.repo_root), args.data_dir)
    rows = read_sources(Path(args.sources), args.expected_sources)
    bad = 0
    defects = 0
    out_lines = ["neuron_id\tneuron_name\tsize_bytes\tsha256\tnodes\troots\ttree_defect"]
    for r in rows:
        f = p["swc"] / f"{r['neuron_name']}.swc"
        if not f.is_file():
            print(f"missing {f}", file=sys.stderr)
            bad += 1
            continue
        size = f.stat().st_size
        if r.get("size_bytes") and int(r["size_bytes"]) != size:
            print(f"size mismatch {r['neuron_name']}: {size} != {r['size_bytes']}", file=sys.stderr)
            bad += 1
            continue
        digest = sha256_file(f)
        if r.get("sha256") and r["sha256"] != digest:
            print(f"sha256 mismatch {r['neuron_name']}", file=sys.stderr)
            bad += 1
            continue
        try:
            raw = f.read_bytes()
            if raw[:200].lstrip().lower().startswith((b"<!doctype", b"<html")):
                raise SwcError("HTML payload")
            parsed = parse_swc(raw.decode("ascii"))
        except TreeDefect as exc:
            # authentic source payload with a topology defect: keep the file,
            # build/verify exclude it whole
            print(f"tree defect (will be excluded at build) {r['neuron_name']}: {exc}")
            defects += 1
            out_lines.append(f"{r['neuron_id']}\t{r['neuron_name']}\t{size}\t{digest}\t\t\t{exc}")
            continue
        except (SwcError, UnicodeDecodeError) as exc:
            print(f"invalid SWC {r['neuron_name']}: {exc}", file=sys.stderr)
            bad += 1
            continue
        out_lines.append(
            f"{r['neuron_id']}\t{r['neuron_name']}\t{size}\t{digest}\t{len(parsed['ids'])}\t{parsed['roots']}\t"
        )
    if bad:
        print(f"validate-downloads: {bad} invalid or missing files", file=sys.stderr)
        return 1
    if defects > MAX_TREE_DEFECTS:
        print(f"validate-downloads: {defects} tree defects > {MAX_TREE_DEFECTS}", file=sys.stderr)
        return 1
    p["dl_manifest"].write_text("\n".join(out_lines) + "\n", encoding="utf-8")
    print(f"validate-downloads ok files={len(rows)} tree_defects={defects} manifest={p['dl_manifest']}")
    return 0


def cmd_build(args) -> int:
    repo_root = Path(args.repo_root)
    p = paths(repo_root, args.data_dir)
    rows = read_sources(Path(args.sources), args.expected_sources)
    if p["samples"].exists():
        for old in p["samples"].glob("*.bin"):
            old.unlink()
    p["samples"].mkdir(parents=True, exist_ok=True)
    p["index"].parent.mkdir(parents=True, exist_ok=True)
    p["filtered"].mkdir(parents=True, exist_ok=True)

    index_rows = []
    excluded = []
    per_file = []
    total_values = 0
    total_bytes = 0
    for r in rows:
        name = r["neuron_name"]
        f = p["swc"] / f"{name}.swc"
        if not f.is_file():
            raise SystemExit(f"missing local source {f}; run download.sh")
        if r.get("size_bytes") and int(r["size_bytes"]) != f.stat().st_size:
            raise SystemExit(f"size mismatch for {name}")
        src_sha = sha256_file(f)
        if r.get("sha256") and r["sha256"] != src_sha:
            raise SystemExit(f"sha256 mismatch for {name}")
        try:
            parsed = parse_swc(f.read_text(encoding="ascii"))
        except TreeDefect as exc:
            reason = f"tree defect: {exc}"
            per_file.append({"neuron_id": int(r["neuron_id"]), "neuron_name": name, "accepted": False, "reason": reason})
            excluded.append((r["neuron_id"], name, reason))
            print(f"exclude {name}: {reason}")
            continue
        ok, reason, stats = classify(parsed)
        stats.update({"neuron_id": int(r["neuron_id"]), "neuron_name": name, "accepted": ok, "reason": reason})
        per_file.append(stats)
        if not ok:
            excluded.append((r["neuron_id"], name, reason))
            print(f"exclude {name}: {reason}")
            continue
        raw = pack_le_f64(parsed["x"])
        stored = unpack_le_f64(raw)
        out = p["samples"] / f"{name}.bin"
        out.write_bytes(raw)
        index_rows.append(
            {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel(p["base"], out),
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(stored),
                "min": min(stored),
                "max": max(stored),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "neuron_id": int(r["neuron_id"]),
                "neuron_name": name,
                "source_sha256": src_sha,
                "source_url": r["url"],
            }
        )
        total_values += len(stored)
        total_bytes += len(raw)

    with p["index"].open("w", encoding="utf-8") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    with (p["filtered"] / "excluded.tsv").open("w", encoding="utf-8") as fh:
        fh.write("neuron_id\tneuron_name\treason\n")
        for e in excluded:
            fh.write("\t".join(e) + "\n")
    with (p["filtered"] / "per_file_stats.jsonl").open("w", encoding="utf-8") as fh:
        for s in per_file:
            fh.write(json.dumps(s, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sources": len(rows),
        "samples": len(index_rows),
        "excluded": len(excluded),
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
    }
    (p["filtered"] / "build_summary.json").write_text(json.dumps(summary, indent=2) + "\n")
    print(json.dumps(summary))
    if not index_rows:
        raise SystemExit("no samples emitted")
    return 0


def read_manifest_series(recipe_dir: Path) -> dict:
    try:
        import tomllib  # type: ignore
    except ModuleNotFoundError:  # pragma: no cover
        return {}
    mpath = recipe_dir / "manifest.toml"
    if not mpath.is_file():
        print(f"warning: no manifest at {mpath}; skipping manifest totals check")
        return {}
    with mpath.open("rb") as fh:
        m = tomllib.load(fh)
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    return {}


def cmd_verify(args) -> int:
    repo_root = Path(args.repo_root)
    p = paths(repo_root, args.data_dir)
    rows = read_sources(Path(args.sources), args.expected_sources)
    fails: list[str] = []

    index = {}
    with p["index"].open(encoding="utf-8") as fh:
        for line in fh:
            row = json.loads(line)
            for key, want in (
                ("dataset_id", DATASET_ID),
                ("series_id", SERIES_ID),
                ("numeric_kind", "float"),
                ("bit_width", 64),
                ("float_format", "ieee754"),
                ("endianness", "little"),
                ("element_size_bytes", 8),
            ):
                if row.get(key) != want:
                    fails.append(f"index {row.get('neuron_name')}: {key}={row.get(key)!r}")
            if row["neuron_name"] in index:
                fails.append(f"duplicate index row {row['neuron_name']}")
            index[row["neuron_name"]] = row

    expected_excluded = []
    accepted_names = []
    seen_hashes: dict[str, str] = {}
    total_values = 0
    total_bytes = 0
    lattice_on = 0
    tree_defects = 0
    for r in rows:
        name = r["neuron_name"]
        f = p["swc"] / f"{name}.swc"
        text = f.read_bytes().decode("ascii")
        xs, ids, pars = verify_parse(text)
        # structure: unique ids, every parent present or -1, at least one root
        # topology defects -> whole-file exclusion (same policy as build)
        idset = set(ids)
        defect = (
            len(idset) != len(ids)
            or -1 not in pars
            or any(q != -1 and q not in idset for q in pars)
            or any(q == i for i, q in zip(ids, pars))
        )
        if defect:
            expected_excluded.append(name)
            tree_defects += 1
            if name in index:
                fails.append(f"{name}: tree defect but indexed")
            continue
        # independent homogeneity decision
        on = sum(1 for x in xs if abs(x / LATTICE_STEP - round(x / LATTICE_STEP)) <= LATTICE_TOL)
        keep = (
            len(xs) >= MIN_NODES
            and min(xs) >= X_MIN
            and max(xs) <= X_MAX
            and on / len(xs) >= MIN_LATTICE_SHARE
            and len(set(xs)) >= 2
        )
        if not keep:
            expected_excluded.append(name)
            if name in index:
                fails.append(f"{name}: should have been excluded but is indexed")
            continue
        accepted_names.append(name)
        row = index.get(name)
        if row is None:
            fails.append(f"{name}: accepted by verify but missing from index")
            continue
        sample = p["base"] / row["sample_path"]
        raw = sample.read_bytes()
        expect = array.array("d", xs)
        if sys.byteorder != "little":
            expect.byteswap()
        if raw != expect.tobytes():
            fails.append(f"{name}: sample bytes differ from re-derived X column")
            continue
        stored = unpack_le_f64(raw)
        if len(set(stored)) < 2:
            fails.append(f"{name}: constant sample")
        if row["value_count"] != len(stored) or row["sample_size_bytes"] != len(raw):
            fails.append(f"{name}: index count/size mismatch")
        if row["min"] != min(stored) or row["max"] != max(stored):
            fails.append(f"{name}: index min/max mismatch")
        digest = hashlib.sha256(raw).hexdigest()
        if row["sha256"] != digest:
            fails.append(f"{name}: sample sha256 mismatch")
        if digest in seen_hashes:
            fails.append(f"{name}: duplicate sample content of {seen_hashes[digest]}")
        seen_hashes[digest] = name
        total_values += len(stored)
        total_bytes += len(raw)
        lattice_on += on

    extra = set(index) - set(accepted_names)
    if extra:
        fails.append(f"index has {len(extra)} rows not accepted by verify")
    on_disk = {q.name for q in p["samples"].glob("*.bin")}
    want_disk = {Path(index[n]["sample_path"]).name for n in accepted_names if n in index}
    if on_disk != want_disk:
        fails.append(f"sample directory mismatch: {len(on_disk ^ want_disk)} stray/missing files")

    if tree_defects > MAX_TREE_DEFECTS:
        fails.append(f"{tree_defects} tree-defective files > {MAX_TREE_DEFECTS}")
    if total_values < 10000:
        fails.append("below 10,000 primary values floor")
    counts = sorted(index[n]["value_count"] for n in accepted_names if n in index)
    median = counts[len(counts) // 2] if counts else 0
    if median < 1000:
        fails.append(f"median sample {median} values < 1,000")
    if total_bytes > 1_000_000_000:
        fails.append("primary bytes exceed 1 GB cap")

    series = read_manifest_series(Path(args.recipe_dir))
    if series:
        if int(series.get("sample_count", -1)) != len(accepted_names):
            fails.append(f"manifest sample_count {series.get('sample_count')} != realized {len(accepted_names)}")
        if int(series.get("total_size_bytes", -1)) != total_bytes:
            fails.append(f"manifest total_size_bytes {series.get('total_size_bytes')} != realized {total_bytes}")

    summary = {
        "samples": len(accepted_names),
        "excluded": len(expected_excluded),
        "tree_defects": tree_defects,
        "total_values": total_values,
        "total_size_bytes": total_bytes,
        "median_values": median,
        "x_lattice_share": round(lattice_on / total_values, 6) if total_values else 0,
    }
    print(json.dumps(summary))
    if expected_excluded:
        print("excluded: " + ", ".join(expected_excluded))
    if fails:
        for msg in fails[:50]:
            print("FAIL " + msg, file=sys.stderr)
        print(f"verify failed: {len(fails)} problems", file=sys.stderr)
        return 1
    print("verify ok")
    return 0


# ---------------------------------------------------------------- self-test


def cmd_selftest(_args) -> int:
    good = (
        "##n type x y z r parent\n"
        "1 1 287.85200000000003 161.11280000000002 137.404 1 -1\n"
        "2 3 287.5732 161.2792 137.7608 1 3\n"  # parent appears later in file
        "3 3 287.8016 161.1564 137.4792 1 1\n"
        "4 3 287.3132 161.16479999999999 137.9072 1 2\n"
    )
    p = parse_swc(good)
    assert p["ids"] == [1, 2, 3, 4] and p["parents"] == [-1, 3, 1, 2], p
    assert p["x"][0] == 287.85200000000003 and p["roots"] == 1
    assert abs(lattice_share(p["x"]) - 1.0) < 1e-12
    xs_v, ids_v, pars_v = verify_parse(good)
    assert xs_v == p["x"] and ids_v == p["ids"] and pars_v == p["parents"]
    raw = pack_le_f64(p["x"])
    assert len(raw) == 32 and unpack_le_f64(raw) == p["x"]
    # byte-exact little-endian encoding of 287.85200000000003
    import struct

    assert raw[:8] == struct.pack("<d", 287.85200000000003)
    # malformed / invalid trees
    for bad, why, tree in (
        ("1 1 1.0 2.0 3.0 1 -1\n2 3 1.0 2.0 3.0 1 9\n", "dangling", True),
        ("1 1 1.0 2.0 3.0 1 2\n2 3 1.0 2.0 3.0 1 1\n", "no root", True),
        ("1 1 1.0 2.0 3.0 1\n", "columns", False),
        ("1 1 nan 2.0 3.0 1 -1\n", "nan", False),
        ("1 1 1.0 2.0 3.0 1 -1\n1 3 1.0 2.0 3.0 1 1\n", "dup id", True),
        ("1 1 1.0 2.0 3.0 1 -1\n2 3 1.0 2.0 3.0 1 2\n", "self-parent", True),
        ("<html>oops</html>\n", "html", False),
    ):
        try:
            parse_swc(bad)
        except TreeDefect:
            assert tree, f"{why} classified as tree defect"
        except SwcError:
            assert not tree, f"{why} not classified as tree defect"
        else:
            raise AssertionError(f"parse_swc accepted bad input ({why})")
    # classification: micrometre-scale file must be rejected, lattice-violating file rejected
    base = [100.0 + 0.0004 * i for i in range(1200)]
    ok, _, _ = classify({"x": base, "xtok": [repr(v) for v in base], "roots": 1})
    assert ok
    um = [v * 25.0 for v in base]
    ok, reason, _ = classify({"x": um, "xtok": [repr(v) for v in um], "roots": 1})
    assert not ok and "range" in reason, reason
    off = [v + 0.00013 for v in base]
    ok, reason, _ = classify({"x": off, "xtok": [repr(v) for v in off], "roots": 1})
    assert not ok and "lattice" in reason, reason
    short = base[:1]
    ok, reason, _ = classify({"x": short, "xtok": [repr(v) for v in short], "roots": 1})
    assert not ok and "nodes" in reason
    with tempfile.TemporaryDirectory() as td:
        f = Path(td) / "t.swc"
        f.write_text(good)
        assert len(sha256_file(f)) == 64
    print("selftest ok")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["selftest", "validate-downloads", "build", "verify"])
    ap.add_argument("--repo-root", default=".")
    ap.add_argument("--data-dir", default=os.environ.get("DATA_DIR", ".data"))
    ap.add_argument("--sources", default="")
    ap.add_argument("--recipe-dir", default="")
    ap.add_argument("--expected-sources", type=int, default=EXPECTED_SOURCES)
    args = ap.parse_args()
    return {
        "selftest": cmd_selftest,
        "validate-downloads": cmd_validate_downloads,
        "build": cmd_build,
        "verify": cmd_verify,
    }[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
