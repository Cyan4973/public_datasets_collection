#!/usr/bin/env python3
"""Independent verifier for nea_jeff40_neutron_mf33_relative_covariance_f64.

Re-derives every sample from the downloaded zip with a separate MF33 walker
(a single forward cursor over all MF33 lines of a file and a regex number
parser; no code shared with build.py / endf_mf33.py), re-applies the same
selection policy, and checks sample bytes, index rows, stats and manifest
totals.  Rejects non-finite, constant, structurally misaligned or degenerate streams.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures
import hashlib
import io
import json
import math
import os
import re
import struct
import tomllib
import zipfile
from pathlib import Path

DATASET_ID = "nea_jeff40_neutron_mf33_relative_covariance_f64"
SERIES_ID = "jeff40_neutron_mf33_relative_covariance_f64"
MIN_VALUES = 100
DEGENERATE_MODE_SHARE = 0.99
NEAR_DUP_SHARE = 0.9
NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))(?:[eEdD]?([+-]\d+)|[eEdD](\d+))?$")


def num(tok: str) -> float:
    t = tok.replace(" ", "")
    if t == "":
        return 0.0
    m = NUM.match(t)
    if not m:
        raise ValueError(f"bad numeric token {tok!r}")
    mant, es, ep = m.groups()
    if es is None and ep is None:
        v = float(mant)
    else:
        v = float(f"{mant}e{int(es) if es is not None else int(ep)}")
    if not math.isfinite(v):
        raise ValueError(f"non-finite token {tok!r}")
    return v


def ival(tok: str) -> int:
    t = tok.strip()
    return int(t) if t else 0


class Cursor:
    """Forward cursor over the MF33 (MT > 0) lines of one ENDF file."""

    def __init__(self, text_lines):
        self.rows: list[tuple[int, int, str]] = []
        for line in text_lines:
            s = line.rstrip("\r\n").ljust(80)
            if s[70:72].strip() != "33":
                continue
            mt_txt = s[72:75].strip()
            if not mt_txt.isdigit() or int(mt_txt) == 0:
                continue
            self.rows.append((int(s[66:70]), int(mt_txt), s[:66]))
        self.i = 0
        self.mt = None

    def done(self) -> bool:
        return self.i >= len(self.rows)

    def line(self) -> list[str]:
        if self.i >= len(self.rows) or self.rows[self.i][1] != self.mt:
            raise ValueError(f"MT{self.mt}: record runs past the end of its section")
        d = self.rows[self.i][2]
        self.i += 1
        return [d[k:k + 11] for k in (0, 11, 22, 33, 44, 55)]

    def items(self, n: int) -> list[str]:
        toks: list[str] = []
        for _ in range(-(-n // 6)):
            toks.extend(self.line())
        for pad in toks[n:]:
            if pad.strip() and num(pad) != 0.0:
                raise ValueError(f"MT{self.mt}: non-zero LIST padding {pad!r}")
        return toks[:n]


def ascending(xs: list[float]) -> bool:
    return bool(xs) and xs[0] >= 0.0 and xs[-1] <= 1e10 and all(b >= a for a, b in zip(xs, xs[1:]))


def walk(text_lines) -> tuple[bool, int | None, list[float], int, list[tuple[int, str]]]:
    """Return (has_mf33, MAT, kept values, kept values in cross-material subsections,
    per kept NI LIST record (kept count, sha256 of the kept values as '<d'))."""
    cur = Cursor(text_lines)
    if cur.done():
        return False, None, [], 0, []
    mats = {r[0] for r in cur.rows}
    if len(mats) != 1:
        raise ValueError(f"several MATs in MF33: {mats}")
    out: list[float] = []
    recs: list[tuple[int, str]] = []
    cross_vals = 0
    seen_mt: set[int] = set()
    while not cur.done():
        cur.mt = cur.rows[cur.i][1]
        if cur.mt in seen_mt:
            raise ValueError(f"MT{cur.mt} section repeated")
        seen_mt.add(cur.mt)
        nl = ival(cur.line()[5])
        for _ in range(nl):
            c = cur.line()
            mat1, nc, ni = ival(c[2]), ival(c[4]), ival(c[5])
            for _ in range(nc):
                cur.line()
                h = cur.line()
                cur.items(ival(h[4]))
            for _ in range(ni):
                h = cur.line()
                ls, lb, nt, ne = ival(h[2]), ival(h[3]), ival(h[4]), ival(h[5])
                d = cur.items(nt)
                if lb in (0, 2, 3, 4, 8):  # absolute, F_k std-dev components, two-grid
                    if nt != 2 * ne:
                        raise ValueError(f"MT{cur.mt}: LB={lb} NT/NP mismatch")
                    continue
                if lb == 1:
                    if nt != 2 * ne:
                        raise ValueError(f"MT{cur.mt}: LB={lb} NT/NP mismatch")
                    e = [num(x) for x in d[0::2]]
                    vals = [num(x) for x in d[1:2 * ne - 1:2]]
                elif lb == 5:
                    if not ((ls == 1 and nt == ne * (ne + 1) // 2) or (ls == 0 and nt == ne * (ne - 1) + 1)):
                        raise ValueError(f"MT{cur.mt}: LB=5 LS={ls} NT={nt} NE={ne} mismatch")
                    e = [num(x) for x in d[:ne]]
                    vals = [num(x) for x in d[ne:]]
                    want = ne * (ne - 1) // 2 if ls == 1 else (ne - 1) ** 2
                    if len(vals) != want:
                        raise ValueError(f"MT{cur.mt}: LB=5 value count")
                elif lb == 6:
                    nec, rem = divmod(nt - 1, ne) if ne > 0 else (0, 1)
                    if rem:
                        raise ValueError(f"MT{cur.mt}: LB=6 NT/NER mismatch")
                    e = [num(x) for x in d[:ne]]
                    if not ascending([num(x) for x in d[ne:ne + nec]]):
                        raise ValueError(f"MT{cur.mt}: LB=6 column grid not ascending")
                    vals = [num(x) for x in d[ne + nec:]]
                    if len(vals) != (ne - 1) * (nec - 1):
                        raise ValueError(f"MT{cur.mt}: LB=6 value count")
                else:
                    raise ValueError(f"MT{cur.mt}: unexpected LB={lb}")
                if not ascending(e):
                    raise ValueError(f"MT{cur.mt}: LB={lb} energy grid not ascending")
                out.extend(vals)
                recs.append((len(vals), hashlib.sha256(b"".join(struct.pack("<d", x) for x in vals)).hexdigest()))
                if mat1 != 0:
                    cross_vals += len(vals)
        if not cur.done() and cur.rows[cur.i][1] == cur.mt:
            raise ValueError(f"MT{cur.mt}: lines left over after the declared subsections")
    return True, mats.pop(), out, cross_vals, recs


def rederive_text(text_lines) -> dict:
    has, mat, vals, cross, recs = walk(text_lines)
    payload = struct.pack(f"<{len(vals)}d", *vals)
    return {"has_mf33": has, "mat": mat, "payload": payload, "cross": cross, "recs": recs}


def near_duplicate(kept_hashes: dict[str, list[str]], recs: list[tuple[int, str]]) -> tuple[float, str | None]:
    """Share of a member's kept values in records already present in kept members,
    and the kept member contributing most (ties: earliest name). kept_hashes maps
    hash -> kept members holding it, in keep order."""
    hits: dict[str, int] = {}
    hit_total = 0
    for n, h in recs:
        holders = kept_hashes.get(h)
        if holders:
            hit_total += n
            hits[holders[0]] = hits.get(holders[0], 0) + n
    total = sum(n for n, _ in recs)
    best = min(hits, key=lambda k: (-hits[k], k)) if hits else None
    return (hit_total / total if total else 0.0), best


def rederive(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
        try:
            res = rederive_text(io.TextIOWrapper(raw, encoding="latin-1", newline=None))
        except ValueError as exc:
            raise RuntimeError(f"{member}: {exc}") from None
    res["member"] = member
    return res


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", required=True)
    ap.add_argument("--members", required=True)
    ap.add_argument("--samples-dir", required=True)
    ap.add_argument("--index", required=True)
    ap.add_argument("--stats", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--jobs", type=int, default=min(8, os.cpu_count() or 1))
    a = ap.parse_args()
    data_root = Path(a.data_root).resolve()
    errors: list[str] = []

    members = sorted(x.strip() for x in Path(a.members).read_text(encoding="ascii").splitlines() if x.strip())
    with zipfile.ZipFile(a.zip) as zf:
        if sorted(zf.namelist()) != members:
            errors.append("zip members differ from pinned list")

    rows = [json.loads(line) for line in Path(a.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        errors.append("duplicate source_member in index")

    expected_keep: list[str] = []
    expected_excl: dict[str, str] = {}
    near_dup_detail: dict[str, tuple[str | None, float]] = {}
    seen: dict[str, str] = {}
    kept_hashes: dict[str, list[str]] = {}
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(rederive, [(a.zip, m) for m in members], chunksize=4):
            m = res["member"]
            payload = res["payload"]
            n = len(payload) // 8
            if not res["has_mf33"]:
                expected_excl[m] = "no_mf33"
                continue
            if n == 0:
                expected_excl[m] = "no_relative_values"
                continue
            if n < MIN_VALUES:
                expected_excl[m] = "below_min_values"
                continue
            cells = collections.Counter(payload[i:i + 8] for i in range(0, len(payload), 8))
            if len(cells) < 2:
                expected_excl[m] = "constant"
                continue
            if max(cells.values()) >= DEGENERATE_MODE_SHARE * n:
                expected_excl[m] = "degenerate_fill"
                continue
            h = hashlib.sha256(payload).hexdigest()
            if h in seen:
                expected_excl[m] = "duplicate_stream"
                continue
            share, dup_of = near_duplicate(kept_hashes, res["recs"])
            if share >= NEAR_DUP_SHARE:
                expected_excl[m] = "near_duplicate_blocks"
                near_dup_detail[m] = (dup_of, round(share, 6))
                continue
            seen[h] = m
            for _, bh in res["recs"]:
                kept_hashes.setdefault(bh, []).append(m)
            expected_keep.append(m)
            row = by_member.get(m)
            if row is None:
                errors.append(f"{m}: expected sample missing from index")
                continue
            path = data_root / row["sample_path"]
            data = path.read_bytes() if path.is_file() else b""
            if data != payload:
                errors.append(f"{m}: sample bytes differ from independent re-derivation")
                continue
            vals = struct.unpack(f"<{n}d", data)
            if not all(math.isfinite(v) for v in vals):
                errors.append(f"{m}: non-finite value")
            distinct = len({data[i:i + 8] for i in range(0, len(data), 8)})
            checks = {
                "value_count": n,
                "sample_size_bytes": len(data),
                "sha256": h,
                "min": min(vals),
                "max": max(vals),
                "zero_count": sum(1 for v in vals if v == 0.0),
                "negative_count": sum(1 for v in vals if v < 0.0),
                "distinct_count": distinct,
                "mat": res["mat"],
                "values_cross_material": res["cross"],
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    errors.append(f"{m}: index {k}={row.get(k)!r} != re-derived {v!r}")
            for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                         ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                         ("element_size_bytes", 8)):
                if row.get(k) != v:
                    errors.append(f"{m}: index {k}={row.get(k)!r} expected {v!r}")

    if sorted(by_member) != sorted(expected_keep):
        errors.append(f"index members differ from re-derived selection: extra={sorted(set(by_member) - set(expected_keep))} "
                      f"missing={sorted(set(expected_keep) - set(by_member))}")
    series_dir = Path(a.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in series_dir.iterdir()) if series_dir.is_dir() else []
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        errors.append("sample directory contents differ from index")

    stats = json.loads(Path(a.stats).read_text(encoding="utf-8"))
    stats_excl = {e["member"]: e["reason"] for e in stats.get("excluded", [])}
    if stats_excl != expected_excl:
        diff = {k: (stats_excl.get(k), expected_excl.get(k)) for k in set(stats_excl) | set(expected_excl)
                if stats_excl.get(k) != expected_excl.get(k)}
        errors.append(f"stats exclusions differ from re-derived: {diff}")
    for e in stats.get("excluded", []):
        if e.get("reason") == "near_duplicate_blocks":
            want = near_dup_detail.get(e["member"])
            if want is None or (e.get("duplicate_of"), e.get("duplicate_value_share")) != want:
                errors.append(f"{e['member']}: near-duplicate detail {e.get('duplicate_of')!r}/"
                              f"{e.get('duplicate_value_share')!r} != re-derived {want!r}")

    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2] if sizes else 0
    if total_values < 10000 or median < 1000:
        errors.append(f"below floor: total_values={total_values} median={median}")
    if total_bytes > 1_000_000_000:
        errors.append(f"primary output exceeds 1 GB: {total_bytes}")
    if stats.get("total_values") != total_values or stats.get("sample_count") != len(rows):
        errors.append("stats totals differ from index")
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1 or len(manifest.get("series", [])) != 1:
        errors.append("manifest must declare exactly one series with the expected id")
    else:
        s = series[0]
        if s.get("sample_count") != len(rows) or s.get("total_size_bytes") != total_bytes:
            errors.append(f"manifest counts sample_count={s.get('sample_count')} total_size_bytes={s.get('total_size_bytes')} "
                          f"!= realized {len(rows)} / {total_bytes}")
    zero_fraction = sum(r["zero_count"] for r in rows) / total_values if total_values else 0
    print(json.dumps({"samples": len(rows), "total_values": total_values, "total_bytes": total_bytes,
                      "median_values": median, "zero_fraction": round(zero_fraction, 4),
                      "excluded": len(expected_excl)}, sort_keys=True))
    if errors:
        for e in errors[:200]:
            print("ERROR", e)
        return 1
    print("verify_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
