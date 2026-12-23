#!/usr/bin/env python3
"""Verify: re-derive every sample from the pinned zXXX.tab files with an independent
token-based parser and check samples, index, and manifest.

Checks (any failure exits non-zero):
- every pinned source file still has its pinned size and git blob SHA-1 (and SHA-256 when pinned)
- each sample is byte-identical to the RHO(J) values re-parsed from its source file, in
  file order [nucleus][parity +,-][energy row][J]
- all values finite and >= 0, no sample constant or all-zero, no sample with zero share >= 90 %,
  overall zero share < 50 %, overall share of values above float32 max >= 1 %
- index fields (paths, typing, sizes, counts, nuclei, min/max from stored float64,
  zero/above-f32 counts, sha256) and manifest sample_count / total_size_bytes match
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import tomllib
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ripl_common as rc  # noqa: E402  (constants and pins only; parsing below is independent)

LABELS = ["U[MeV]", "T[MeV]", "NCUMUL", "RHOOBS", "RHOTOT"]
DIGITS = set("0123456789")


def _token_value(t: str) -> float:
    """Validate a 1p e9.2 token without regex: d.ddE[+-]dd, normalised, non-negative."""
    if t == "0.00E+00":
        return 0.0
    if (len(t) != 8 or t[0] not in "123456789" or t[1] != "." or t[2] not in DIGITS or t[3] not in DIGITS
            or t[4] != "E" or t[5] not in "+-" or t[6] not in DIGITS or t[7] not in DIGITS):
        raise ValueError(f"bad e9.2 token {t!r}")
    return float(t)


def parse_tab_independent(data: bytes, z: int) -> tuple[list[float], list[int]]:
    text = data.decode("ascii")  # raises on non-ASCII
    lines = text.split("\n")
    vals: list[float] = []
    masses: list[int] = []
    i = 0
    n = len(lines)
    blocks = 0
    while i < n:
        line = lines[i]
        if line.strip() == "":
            i += 1
            continue
        # block: star, banner, star, header, 60 rows
        if i + 63 >= n:
            raise ValueError(f"line {i + 1}: truncated block")
        star1, ban, star2, head = lines[i:i + 4]
        for s in (star1, star2):
            if s[:20] != " " * 20 or set(s[20:].rstrip()) != {"*"}:
                raise ValueError(f"line {i + 1}: expected star line")
        tok = ban.split()
        # tokens: '*', 'Z=', '8', 'A=', '16:', 'Positive-Parity', ...  (Z= / A= may be glued)
        joined = ban.replace(" ", "")
        if not joined.startswith("*Z=") or "Parity" not in ban or not tok[-1] == "*":
            raise ValueError(f"line {i + 2}: bad banner")
        zz = int(joined[3:joined.index("A=")])
        aa = int(joined[joined.index("A=") + 2:joined.index(":")])
        par = joined[joined.index(":") + 1:joined.index("-Parity")]
        if zz != z:
            raise ValueError(f"line {i + 2}: Z {zz} != {z}")
        if blocks % 2 == 0:
            if par != "Positive" or (masses and aa <= masses[-1]):
                raise ValueError(f"line {i + 2}: expected positive block with increasing A")
            masses.append(aa)
        elif par != "Negative" or aa != masses[-1]:
            raise ValueError(f"line {i + 2}: expected negative block for A={masses[-1]}")
        htok = head.split()
        spins = [f"J={2 * j + 1:02d}/2" if aa % 2 else f"J={j:02d}" for j in range(rc.N_SPINS)]
        if htok != LABELS + spins:
            raise ValueError(f"line {i + 4}: header tokens differ")
        for r in range(rc.N_ENERGIES):
            row = lines[i + 4 + r]
            t = row.split()
            if len(t) != 2 + rc.N_FIELDS:
                raise ValueError(f"line {i + 5 + r}: {len(t)} tokens")
            if ("%7s%7s " % (t[0], t[1])) + "".join(" " + x for x in t[2:]) != row:
                raise ValueError(f"line {i + 5 + r}: not fixed-width (f7.2,f7.3,1x,53e9.2)")
            if float(t[0]) != rc.ENERGY_GRID[r] or len(t[0].split(".")[1]) != 2 or len(t[1].split(".")[1]) != 3:
                raise ValueError(f"line {i + 5 + r}: U/T column mismatch")
            float(t[1])
            parsed = [_token_value(x) for x in t[2:]]
            vals.extend(parsed[rc.N_AUX_FIELDS:])
        blocks += 1
        i += 4 + rc.N_ENERGIES
    if blocks == 0 or blocks % 2:
        raise ValueError("odd number of parity blocks")
    return vals, masses


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def git_blob_sha1(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    args = ap.parse_args()
    root = args.data_root
    recipe = Path(__file__).resolve().parent.parent
    files = rc.load_files(recipe)
    dl = root / "downloads" / rc.DATASET_ID
    sample_dir = root / "samples" / rc.DATASET_ID / rc.SERIES_ID
    index_path = root / "index" / rc.DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x.strip()]
    if len(rows) != rc.EXPECTED_FILES:
        fail(f"index has {len(rows)} rows, expected {rc.EXPECTED_FILES}")
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    expected_names = [f"z{f['z']:03d}.bin" for f in files]
    if on_disk != expected_names:
        fail(f"sample files on disk differ: {sorted(set(on_disk) ^ set(expected_names))[:10]}")

    tot_vals = tot_bytes = tot_zero = tot_above = tot_nuclei = 0
    for f in files:
        data = (dl / f["name"]).read_bytes()
        if len(data) != f["size"] or git_blob_sha1(data) != f["git_blob_sha1"]:
            fail(f"{f['name']}: size or git blob SHA-1 changed")
        src_sha = hashlib.sha256(data).hexdigest()
        if f["sha256"] and src_sha != f["sha256"]:
            fail(f"{f['name']}: SHA-256 changed")
        try:
            vals, masses = parse_tab_independent(data, f["z"])
        except ValueError as exc:
            fail(f"{f['name']}: {exc}")
        rel = f"samples/{rc.DATASET_ID}/{rc.SERIES_ID}/z{f['z']:03d}.bin"
        r = by_path.get(rel)
        if r is None:
            fail(f"no index row for {rel}")
        out = (root / rel).read_bytes()
        expect = array("d", vals)
        if sys.byteorder != "little":
            expect.byteswap()
        if out != expect.tobytes():
            fail(f"{rel}: bytes differ from re-parsed source")
        stored = array("d")
        stored.frombytes(out)
        if sys.byteorder != "little":
            stored.byteswap()
        if not all(math.isfinite(v) and v >= 0.0 for v in stored):
            fail(f"{rel}: non-finite or negative value")
        mn, mx = min(stored), max(stored)
        zeros = sum(1 for v in stored if v == 0.0)
        above = sum(1 for v in stored if v > rc.F32_MAX)
        if mn == mx or zeros == len(stored):
            fail(f"{rel}: constant or all-zero sample")
        if zeros / len(stored) >= 0.90:
            fail(f"{rel}: zero share {zeros / len(stored):.3f} >= 0.90")
        checks = {
            "dataset_id": rc.DATASET_ID, "series_id": rc.SERIES_ID, "numeric_kind": "float", "bit_width": 64,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(out), "value_count": len(stored), "z": f["z"],
            "source_file": f"{rc.TAB_DIR}/{f['name']}", "source_sha256": src_sha,
            "n_nuclei": len(masses), "mass_numbers": masses, "sample_shape": [len(masses), 2, rc.N_ENERGIES, rc.N_SPINS],
            "zero_count": zeros, "above_f32_max_count": above, "min": mn, "max": mx,
            "min_nonzero": min(v for v in stored if v != 0.0),
            "sha256": hashlib.sha256(out).hexdigest(),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r} != recomputed {v!r}")
        tot_vals += len(stored)
        tot_bytes += len(out)
        tot_zero += zeros
        tot_above += above
        tot_nuclei += len(masses)
        print(f"ok {f['name']} nuclei={len(masses)} values={len(stored)} zero={zeros / len(stored):.3f} "
              f">f32max={above / len(stored):.3f} max={mx:.3g}")
    if (tot_nuclei, tot_vals, tot_bytes) != (rc.EXPECTED_NUCLEI, rc.EXPECTED_VALUES, rc.EXPECTED_BYTES):
        fail(f"totals nuclei={tot_nuclei} values={tot_vals} bytes={tot_bytes} differ from expected")
    if tot_zero / tot_vals >= 0.50:
        fail(f"overall zero share {tot_zero / tot_vals:.4f} >= 0.50")
    if tot_above / tot_vals < 0.01:
        fail(f"only {tot_above / tot_vals:.4f} of values exceed float32 max; float64 not justified")

    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != rc.SERIES_ID:
        fail("manifest must declare exactly one primary series")
    if prim[0]["sample_count"] != len(rows) or prim[0]["total_size_bytes"] != tot_bytes:
        fail(f"manifest sample_count/total_size_bytes {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{tot_bytes}")
    print(f"verify ok: samples={len(rows)} nuclei={tot_nuclei} values={tot_vals} bytes={tot_bytes} "
          f"zero_share={tot_zero / tot_vals:.4f} above_f32_max_share={tot_above / tot_vals:.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
