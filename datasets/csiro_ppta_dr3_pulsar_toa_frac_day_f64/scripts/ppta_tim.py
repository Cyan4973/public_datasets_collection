#!/usr/bin/env python3
"""PPTA DR3 TEMPO2 .tim parser and sample builder (pure standard library).

Subcommands:
  check-download  validate downloaded .tim files (size, pinned sha256, structure)
  build           emit per-pulsar TOA fractional-day f64 + integer-MJD i32 samples
  selftest        run the parser on a synthetic .tim text
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import struct
import sys
from pathlib import Path

DATASET_ID = "csiro_ppta_dr3_pulsar_toa_frac_day_f64"
PRIMARY = "toa_frac_day_f64"
AUX_MJD = "toa_mjd_int_i32"

# TEMPO2 directives that may appear in a FORMAT 1 tim file without changing
# the literal TOA strings. They are counted and skipped.
SKIP_DIRECTIVES = {
    "FORMAT", "MODE", "JUMP", "EFAC", "EQUAD", "T2EFAC", "T2EQUAD",
    "GLOBAL_EFAC", "EMIN", "EMAX", "FMIN", "FMAX", "INFO", "PHASE", "SIGMA",
}
# Directives that would change which lines are TOAs or pull in other files.
# None occur in PPTA DR3; treat as fatal so a silent semantic change is caught.
FATAL_DIRECTIVES = {"INCLUDE", "SKIP", "NOSKIP", "END", "TIME", "TRACK"}

MJD_RE = re.compile(r"^(\d{5})\.(\d{17})$")


def load_table(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="ascii").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        psr, fid, size, sha, count, src = line.split("\t")
        if len(sha) != 64 or not count.isdigit():
            raise SystemExit(f"{psr}: sha256 and toa_count must be pinned in the tim table")
        rows.append({
            "psr": psr,
            "dap_file_id": int(fid),
            "size_bytes": int(size),
            "sha256": sha,
            "toa_count": int(count),
            "source_path": src,
        })
    if len(rows) != 31 or len({r["psr"] for r in rows}) != 31:
        raise SystemExit(f"tim table must list 31 distinct pulsars, got {len(rows)}")
    return rows


def parse_tim(text: str, label: str) -> dict:
    """Return dict with frac strings, int MJDs and bookkeeping for one tim file."""
    if "\r" in text:
        raise ValueError(f"{label}: CR characters present")
    lines = text.split("\n")
    first = lines[0].split()
    if first != ["FORMAT", "1"]:
        raise ValueError(f"{label}: first line is not 'FORMAT 1': {lines[0][:60]!r}")
    fracs: list[str] = []
    mjds: list[int] = []
    sites: dict[str, int] = {}
    directives: dict[str, int] = {}
    commented = 0
    blank = 0
    for lineno, line in enumerate(lines, 1):
        stripped = line.strip()
        if not stripped:
            blank += 1
            continue
        tokens = stripped.split()
        head = tokens[0]
        if head == "C" or stripped.startswith("#"):
            commented += 1
            continue
        if head in FATAL_DIRECTIVES:
            raise ValueError(f"{label}:{lineno}: unsupported directive {head}")
        if head in SKIP_DIRECTIVES:
            directives[head] = directives.get(head, 0) + 1
            continue
        if len(tokens) < 5:
            raise ValueError(f"{label}:{lineno}: short TOA line {stripped[:80]!r}")
        match = MJD_RE.match(tokens[2])
        if not match:
            raise ValueError(f"{label}:{lineno}: MJD token {tokens[2]!r} is not NNNNN.<17 digits>")
        freq = float(tokens[1])
        err = float(tokens[3])
        if not (math.isfinite(freq) and freq > 0 and math.isfinite(err) and err > 0):
            raise ValueError(f"{label}:{lineno}: bad freq/err {tokens[1]!r} {tokens[3]!r}")
        site = tokens[4]
        sites[site] = sites.get(site, 0) + 1
        mjds.append(int(match.group(1)))
        fracs.append(match.group(2))
    if set(sites) != {"pks"}:
        raise ValueError(f"{label}: expected only Parkes site code 'pks', got {sites}")
    if directives.get("FORMAT") != 1:
        raise ValueError(f"{label}: expected exactly one FORMAT directive, got {directives}")
    return {
        "fracs": fracs,
        "mjds": mjds,
        "sites": sites,
        "directives": directives,
        "commented_lines": commented,
        "blank_lines": blank,
    }


def frac_to_double(digits: str) -> float:
    # Python float() of a decimal literal is correctly rounded (round half to even).
    return float("0." + digits)


def check_download(args: argparse.Namespace) -> None:
    rows = load_table(Path(args.table))
    ddir = Path(args.downloads)
    total = 0
    for row in rows:
        path = ddir / f"{row['psr']}.tim"
        data = path.read_bytes()
        if len(data) != row["size_bytes"]:
            raise SystemExit(f"{path.name}: size {len(data)} != pinned {row['size_bytes']}")
        sha = hashlib.sha256(data).hexdigest()
        if row["sha256"] and sha != row["sha256"]:
            raise SystemExit(f"{path.name}: sha256 {sha} != pinned {row['sha256']}")
        text = data.decode("ascii")
        parsed = parse_tim(text, path.name)
        n = len(parsed["fracs"])
        if row["toa_count"] is not None and n != row["toa_count"]:
            raise SystemExit(f"{path.name}: {n} TOAs != pinned {row['toa_count']}")
        if n < 100:
            raise SystemExit(f"{path.name}: implausibly few TOAs ({n})")
        total += n
        print(f"ok {row['psr']} bytes={len(data)} toas={n} sha256={sha}")
    print(f"download_check=ok files={len(rows)} toas={total}")


def build(args: argparse.Namespace) -> None:
    rows = load_table(Path(args.table))
    ddir = Path(args.downloads)
    data_root = Path(args.data_root)
    samples = Path(args.samples_dir)
    index_path = Path(args.index)
    stats_path = Path(args.stats)
    for sub in (PRIMARY, AUX_MJD):
        d = samples / sub
        d.mkdir(parents=True, exist_ok=True)
        for old in d.glob("*.bin"):
            old.unlink()
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path.parent.mkdir(parents=True, exist_ok=True)
    index_rows = []
    stats = {"dataset_id": DATASET_ID, "files": []}
    for row in rows:
        src = ddir / f"{row['psr']}.tim"
        data = src.read_bytes()
        if len(data) != row["size_bytes"]:
            raise SystemExit(f"{src.name}: size mismatch")
        if row["sha256"] and hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise SystemExit(f"{src.name}: sha256 mismatch")
        parsed = parse_tim(data.decode("ascii"), src.name)
        n = len(parsed["fracs"])
        if row["toa_count"] is not None and n != row["toa_count"]:
            raise SystemExit(f"{src.name}: {n} TOAs != pinned {row['toa_count']}")
        values = [frac_to_double(f) for f in parsed["fracs"]]
        for v in values:
            if not (0.0 <= v < 1.0):
                raise SystemExit(f"{src.name}: fraction {v!r} outside [0,1)")
        mjds = parsed["mjds"]
        for m in mjds:
            if not (53000 <= m <= 59700):
                raise SystemExit(f"{src.name}: integer MJD {m} outside 53000..59700")
        prim = struct.pack(f"<{n}d", *values)
        aux = struct.pack(f"<{n}i", *mjds)
        for sid, payload, kind, width, extra in (
            (PRIMARY, prim, "float", 64, {"float_format": "ieee754", "min": min(values), "max": max(values)}),
            (AUX_MJD, aux, "int", 32, {"min": min(mjds), "max": max(mjds)}),
        ):
            out = samples / sid / f"{row['psr']}.bin"
            out.write_bytes(payload)
            entry = {
                "dataset_id": DATASET_ID,
                "series_id": sid,
                "sample_path": str(out.relative_to(data_root)),
                "numeric_kind": kind,
                "bit_width": width,
                "endianness": "little",
                "element_size_bytes": width // 8,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "psr": row["psr"],
                "source_path": row["source_path"],
                "dap_file_id": row["dap_file_id"],
                "source_sha256": hashlib.sha256(data).hexdigest(),
                "sample_sha256": hashlib.sha256(payload).hexdigest(),
            }
            entry.update(extra)
            index_rows.append(entry)
        stats["files"].append({
            "psr": row["psr"],
            "toa_count": n,
            "distinct_fractions": len(set(parsed["fracs"])),
            "mjd_min": min(mjds),
            "mjd_max": max(mjds),
            "sites": parsed["sites"],
            "directives": parsed["directives"],
            "commented_lines": parsed["commented_lines"],
            "blank_lines": parsed["blank_lines"],
            "source_sha256": hashlib.sha256(data).hexdigest(),
        })
        print(f"built {row['psr']} toas={n} mjd={min(mjds)}..{max(mjds)}")
    with index_path.open("w", encoding="utf-8") as fh:
        for entry in index_rows:
            fh.write(json.dumps(entry, sort_keys=True) + "\n")
    counts = sorted(f["toa_count"] for f in stats["files"])
    stats["total_toas"] = sum(counts)
    stats["median_toas"] = counts[len(counts) // 2]
    stats["min_toas"] = counts[0]
    stats["max_toas"] = counts[-1]
    stats["primary_total_bytes"] = 8 * sum(counts)
    stats_path.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    print(f"build_summary samples={len(counts)} toas={stats['total_toas']} median={stats['median_toas']} "
          f"min={counts[0]} max={counts[-1]} primary_bytes={stats['primary_total_bytes']}")


SYNTHETIC = (
    "FORMAT 1\n"
    "MODE 1\n"
    " a.ar 1400.00000000 58486.28819659437871081 4.23400 pks -fe UWL -be Medusa\n"
    "C a.ar 1400.00000000 58486.28819659437871082 4.23400 pks -fe UWL\n"
    "# comment line\n"
    "JUMP\n"
    " b.ar 925.83700000 58486.00000000000000000 7.31200 pks -fe UWL\n"
    " c.ar 925.83700000 53041.99999999999999999 0.07000 pks -fe 1050CM\n"
    " d.ar 925.83700000 53041.50000000000000005 0.07000 pks -fe 1050CM\n"
    "\n"
)


def selftest(_args: argparse.Namespace) -> None:
    parsed = parse_tim(SYNTHETIC, "synthetic")
    assert parsed["fracs"] == ["28819659437871081", "00000000000000000", "99999999999999999", "50000000000000005"], parsed
    assert parsed["mjds"] == [58486, 58486, 53041, 53041]
    assert parsed["commented_lines"] == 2 and parsed["directives"] == {"FORMAT": 1, "MODE": 1, "JUMP": 1}
    vals = [frac_to_double(f) for f in parsed["fracs"]]
    assert vals[1] == 0.0
    # 0.99999999999999999 rounds to 1.0 in binary64; the build rejects it.
    assert vals[2] == 1.0, vals[2]
    assert vals[3] == 0.5 + 5e-17 or vals[3] == 0.5, vals[3]
    from fractions import Fraction
    exact = Fraction(28819659437871081, 10**17)
    assert abs(Fraction(vals[0]) - exact) <= Fraction(math.ulp(vals[0])) / 2
    for bad in (
        "FORMAT 1\n x 1400 58486.2881965943787108 1.0 pks\n",
        "FORMAT 1\n x 1400 58486.28819659437871081 1.0 ao\n",
        "FORMAT 1\nINCLUDE other.tim\n",
        "MODE 1\n",
    ):
        try:
            parse_tim(bad, "bad")
        except ValueError:
            continue
        raise AssertionError(f"accepted bad input {bad!r}")
    print("selftest=ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check-download")
    c.add_argument("--table", required=True)
    c.add_argument("--downloads", required=True)
    b = sub.add_parser("build")
    for name in ("--table", "--downloads", "--samples-dir", "--index", "--stats", "--data-root"):
        b.add_argument(name, required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"check-download": check_download, "build": build, "selftest": selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
