#!/usr/bin/env python3
"""Build / verify the Materials Cloud 2D-SOC Wannier90 hr.dat Re(H) float64 family.

build:  stream-decode Data.7z (pure stdlib, see sevenzip.py), keep the 426
        Data/Wannier_Hamiltonians/{insulators,metals}/<material>/aiida_hr.dat
        members, and write column 6 (Re H_mn(R), eV) of every data row, in
        stored order, as one little-endian float64 sample per material.
verify: re-decode the archive and re-parse every hr.dat with an independent
        strict line-by-line parser, then compare every sample byte-for-byte,
        re-check the index, the manifest totals, and degeneracy guards.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import shutil
import sys
import tomllib
from array import array
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import sevenzip  # noqa: E402

DATASET_ID = "materialscloud_2d_soc_wannier90_hr_hopping_real_f64"
SERIES_ID = "wannier90_hr_real_ev_f64"
EXPECTED_ARCHIVE_BYTES = 408780659
EXPECTED_MEMBERS = {"insulators": 216, "metals": 210}
EXPECTED_MEMBER_BYTES = 4719678462
MEMBER_RE = re.compile(r"Data/Wannier_Hamiltonians/(insulators|metals)/([^/]+)/aiida_hr\.dat")
SAFE_RE = re.compile(r"[A-Za-z0-9_.\-]+")


def wanted(name: str) -> bool:
    return MEMBER_RE.fullmatch(name) is not None


def sample_name(member: str) -> str:
    m = MEMBER_RE.fullmatch(member)
    assert m is not None
    material = m.group(2)
    if "~" in material:
        raise SystemExit(f"unexpected '~' in material folder {material!r}")
    safe = material.replace("|", "~")
    if not re.fullmatch(r"[A-Za-z0-9_.~\-]+", safe):
        raise SystemExit(f"unsanitizable material folder {material!r}")
    return f"{m.group(1)}__{safe}.f64"


def to_le_bytes(values: array) -> bytes:
    if sys.byteorder != "little":
        values = array("d", values)
        values.byteswap()
    return values.tobytes()


# ---------------------------------------------------------------- build parser
def parse_fast(blob: bytes) -> tuple[dict, array]:
    """Vectorised-ish parse: whole-body split, positional structure checks."""
    nl = 0
    header_lines = []
    pos = 0
    for _ in range(3):
        nl = blob.index(b"\n", pos)
        header_lines.append(blob[pos:nl])
        pos = nl + 1
    num_wann = int(header_lines[1])
    nrpts = int(header_lines[2])
    if num_wann <= 0 or nrpts <= 0:
        raise ValueError("non-positive num_wann/nrpts")
    ndeg_lines = -(-nrpts // 15)
    deg_tokens: list[bytes] = []
    for _ in range(ndeg_lines):
        nl = blob.index(b"\n", pos)
        deg_tokens.extend(blob[pos:nl].split())
        pos = nl + 1
    degen = [int(t) for t in deg_tokens]
    if len(degen) != nrpts or min(degen) < 1:
        raise ValueError("bad degeneracy block")
    nk = sum(1.0 / d for d in degen)
    if abs(nk - round(nk)) > 1e-6:
        raise ValueError(f"Wigner-Seitz weights do not sum to an integer k-grid ({nk})")
    body = blob[pos:]
    nw2 = num_wann * num_wann
    rows = nw2 * nrpts
    line_count = body.count(b"\n") + (0 if body.endswith(b"\n") or not body else 1)
    if line_count != rows:
        raise ValueError(f"row count {line_count} != num_wann^2*nrpts {rows}")
    toks = body.split()
    if len(toks) != 7 * rows:
        raise ValueError(f"token count {len(toks)} != 7*rows")
    m_expected = [str(i).encode() for i in range(1, num_wann + 1)] * (num_wann * nrpts)
    if toks[3::7] != m_expected:
        raise ValueError("column 4 (m) does not follow Wannier90 order")
    n_block = [str(i).encode() for i in range(1, num_wann + 1) for _ in range(num_wann)]
    if toks[4::7] != n_block * nrpts:
        raise ValueError("column 5 (n) does not follow Wannier90 order")
    rvecs = set()
    for axis in range(3):
        col = toks[axis::7]
        for b in range(nrpts):
            blk = col[b * nw2 : (b + 1) * nw2]
            if blk.count(blk[0]) != nw2:
                raise ValueError("R vector not constant within a block")
    for b in range(nrpts):
        k = b * nw2 * 7
        rvecs.add((int(toks[k]), int(toks[k + 1]), int(toks[k + 2])))
    if len(rvecs) != nrpts:
        raise ValueError("duplicate R vectors")
    re_vals = array("d", map(float, toks[5::7]))
    meta = {"num_wann": num_wann, "nrpts": nrpts, "kgrid_points": int(round(nk)), "rows": rows,
            "written_on": header_lines[0].decode("ascii", "replace").strip()}
    return meta, re_vals


# --------------------------------------------------------------- verify parser
def parse_strict(blob: bytes) -> tuple[dict, array]:
    """Independent line-by-line parse with per-row token and index checks."""
    text_lines = blob.split(b"\n")
    if text_lines and text_lines[-1] == b"":
        text_lines.pop()
    num_wann = int(text_lines[1].strip())
    nrpts = int(text_lines[2].strip())
    ndeg = (nrpts + 14) // 15
    deg = []
    for line in text_lines[3 : 3 + ndeg]:
        deg += [int(t) for t in line.split()]
    if len(deg) != nrpts:
        raise ValueError("degeneracy count mismatch")
    data = text_lines[3 + ndeg :]
    if len(data) != num_wann * num_wann * nrpts:
        raise ValueError("data row count mismatch")
    out = array("d")
    append = out.append
    i = 0
    prev_r = None
    for line in data:
        t = line.split()
        if len(t) != 7:
            raise ValueError(f"row {i}: {len(t)} tokens")
        m = int(t[3])
        n = int(t[4])
        local = i % (num_wann * num_wann)
        if m != local % num_wann + 1 or n != local // num_wann + 1:
            raise ValueError(f"row {i}: unexpected (m,n)=({m},{n})")
        r = (t[0], t[1], t[2])
        if local == 0:
            prev_r = r
        elif r != prev_r:
            raise ValueError(f"row {i}: R changes inside block")
        v = float(t[5])
        float(t[6])
        append(v)
        i += 1
    return {"num_wann": num_wann, "nrpts": nrpts}, out


def value_stats(vals: array) -> dict:
    zeros = 0
    neg_zeros = 0
    for v in vals:
        if v == 0.0:
            zeros += 1
            if math.copysign(1.0, v) < 0:
                neg_zeros += 1
    finite = all(math.isfinite(v) for v in vals)
    return {"min": min(vals), "max": max(vals), "zero_count": zeros, "negative_zero_count": neg_zeros,
            "all_finite": finite}


# ----------------------------------------------------------------------- build
def build(args) -> None:
    data_root = Path(args.data_root)
    archive_path = args.archive
    if os.path.getsize(archive_path) != EXPECTED_ARCHIVE_BYTES:
        raise SystemExit("archive size mismatch; re-run download.sh")
    arc = sevenzip.open_archive(archive_path)
    members = [m for m in arc.members() if wanted(m[0])]
    counts = {k: sum(1 for m in members if MEMBER_RE.fullmatch(m[0]).group(1) == k) for k in EXPECTED_MEMBERS}
    if counts != EXPECTED_MEMBERS or sum(m[1] for m in members) != EXPECTED_MEMBER_BYTES:
        raise SystemExit(f"unexpected hr.dat inventory {counts}")
    names = [sample_name(m[0]) for m in members]
    if len(set(names)) != len(names):
        raise SystemExit("sanitized sample names collide")

    out_dir = Path(args.samples_dir) / SERIES_ID
    if Path(args.samples_dir).exists():
        shutil.rmtree(args.samples_dir)
    out_dir.mkdir(parents=True)
    Path(args.index).parent.mkdir(parents=True, exist_ok=True)
    Path(args.stats).parent.mkdir(parents=True, exist_ok=True)

    rows_out = []
    total_values = total_zero = total_negzero = 0
    agg = hashlib.sha256()
    for k, (member, blob) in enumerate(sevenzip.iter_members(archive_path, arc, wanted)):
        meta, vals = parse_fast(blob)
        st = value_stats(vals)
        if not st["all_finite"]:
            raise SystemExit(f"non-finite value in {member}")
        if st["min"] == st["max"]:
            raise SystemExit(f"constant sample {member}")
        payload = to_le_bytes(vals)
        name = sample_name(member)
        path = out_dir / name
        path.write_bytes(payload)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(digest.encode())
        material_class = MEMBER_RE.fullmatch(member).group(1)
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(path.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(vals),
            "source_member": member,
            "material_class": material_class,
            "material": MEMBER_RE.fullmatch(member).group(2),
            "num_wann": meta["num_wann"],
            "nrpts": meta["nrpts"],
            "kgrid_points": meta["kgrid_points"],
            "min": st["min"],
            "max": st["max"],
            "zero_count": st["zero_count"],
            "negative_zero_count": st["negative_zero_count"],
            "sha256": digest,
        }
        rows_out.append(row)
        total_values += len(vals)
        total_zero += st["zero_count"]
        total_negzero += st["negative_zero_count"]
        print(f"[{k + 1}/{len(members)}] {member} num_wann={meta['num_wann']} nrpts={meta['nrpts']} "
              f"values={len(vals)} min={st['min']} max={st['max']}", flush=True)
    if len(rows_out) != len(members):
        raise SystemExit("not all members were decoded")
    with open(args.index, "w") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows_out)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows_out),
        "total_values": total_values,
        "total_size_bytes": 8 * total_values,
        "median_values": sizes[len(sizes) // 2],
        "min_values": sizes[0],
        "max_values": sizes[-1],
        "zero_fraction": total_zero / total_values,
        "negative_zero_fraction": total_negzero / total_values,
        "class_counts": counts,
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    }
    Path(args.stats).write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(json.dumps(stats, indent=2, sort_keys=True))


# ---------------------------------------------------------------------- verify
INDEX_KEYS = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count"]


def verify(args) -> None:
    data_root = Path(args.data_root)
    manifest = tomllib.loads(Path(args.manifest).read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("manifest must declare exactly the one primary series")
    series = series[0]
    rows = [json.loads(line) for line in Path(args.index).read_text().splitlines() if line.strip()]
    by_member = {}
    for row in rows:
        for key in INDEX_KEYS:
            if key not in row:
                raise SystemExit(f"index row missing {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, "float", 64, "little", 8, "ieee754"):
            raise SystemExit(f"bad index typing for {row['sample_path']}")
        if row["sample_size_bytes"] != 8 * row["value_count"]:
            raise SystemExit("sample_size_bytes != 8*value_count")
        if row["source_member"] in by_member:
            raise SystemExit("duplicate source member in index")
        by_member[row["source_member"]] = row
    on_disk = sorted(p.name for p in (Path(args.samples_dir) / SERIES_ID).iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        raise SystemExit("sample directory does not match index (stray or missing files)")
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if len(rows) != series["sample_count"] or total_bytes != series["total_size_bytes"]:
        raise SystemExit(f"manifest totals mismatch: index {len(rows)}/{total_bytes} vs manifest "
                         f"{series['sample_count']}/{series['total_size_bytes']}")
    if total_bytes > 1_000_000_000:
        raise SystemExit("primary output exceeds 1 GB")

    arc = sevenzip.open_archive(args.archive)
    expected = [m[0] for m in arc.members() if wanted(m[0])]
    if sorted(expected) != sorted(by_member):
        raise SystemExit("index members differ from archive inventory")
    seen = 0
    total_zero = 0
    for member, blob in sevenzip.iter_members(args.archive, arc, wanted):
        row = by_member[member]
        meta, vals = parse_strict(blob)
        payload = to_le_bytes(vals)
        disk = (data_root / row["sample_path"]).read_bytes()
        if disk != payload:
            raise SystemExit(f"sample bytes differ from re-derived values for {member}")
        if hashlib.sha256(disk).hexdigest() != row["sha256"]:
            raise SystemExit(f"sha256 mismatch for {member}")
        if (meta["num_wann"], meta["nrpts"]) != (row["num_wann"], row["nrpts"]):
            raise SystemExit(f"header mismatch for {member}")
        if len(vals) < 1000:
            raise SystemExit(f"sample below 1000 values: {member}")
        st = value_stats(vals)
        if not st["all_finite"] or st["min"] != row["min"] or st["max"] != row["max"]:
            raise SystemExit(f"min/max/finite check failed for {member}")
        if st["zero_count"] != row["zero_count"] or st["negative_zero_count"] != row["negative_zero_count"]:
            raise SystemExit(f"zero-count mismatch for {member}")
        distinct = len(set(vals))
        if distinct < 50 or st["zero_count"] > 0.95 * len(vals):
            raise SystemExit(f"degenerate sample {member}: distinct={distinct} zeros={st['zero_count']}")
        total_zero += st["zero_count"]
        seen += 1
        if seen % 25 == 0:
            print(f"verified {seen}/{len(rows)}", flush=True)
    if seen != len(rows):
        raise SystemExit("not every indexed sample was re-derived")
    sizes = sorted(r["value_count"] for r in rows)
    print(json.dumps({"verified_samples": seen, "total_size_bytes": total_bytes,
                      "total_values": total_bytes // 8, "median_values": sizes[len(sizes) // 2],
                      "zero_fraction": total_zero / (total_bytes // 8)}, indent=2))
    print("verify=ok")


def inspect(args) -> None:
    arc = sevenzip.open_archive(args.archive)
    members = [m for m in arc.members() if wanted(m[0])]
    counts = {k: sum(1 for m in members if MEMBER_RE.fullmatch(m[0]).group(1) == k) for k in EXPECTED_MEMBERS}
    total = sum(m[1] for m in members)
    print(f"files={len(arc.names)} streams={sum(arc.has_stream)} hr_members={len(members)} "
          f"classes={counts} hr_bytes={total}")
    if counts != EXPECTED_MEMBERS or total != EXPECTED_MEMBER_BYTES:
        raise SystemExit("unexpected archive inventory")
    if any(m[2] is None for m in members):
        raise SystemExit("hr.dat member without CRC")
    print("archive_inventory=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["build", "verify", "inspect"])
    ap.add_argument("--archive", required=True)
    ap.add_argument("--samples-dir")
    ap.add_argument("--index")
    ap.add_argument("--stats")
    ap.add_argument("--manifest")
    ap.add_argument("--data-root")
    args = ap.parse_args()
    {"build": build, "verify": verify, "inspect": inspect}[args.command](args)


if __name__ == "__main__":
    main()
