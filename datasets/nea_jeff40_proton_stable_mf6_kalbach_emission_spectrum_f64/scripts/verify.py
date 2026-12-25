#!/usr/bin/env python3
"""Independent verifier for nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64.

Re-derives every sample from the downloaded zip with a separate token-stream
ENDF reader (no code shared with build.py / endf_mf6.py): it first collects
all MF6/MT5 lines of a member, then walks them by record position with its own
regex float parser.  It re-applies the selection policy, checks sample bytes,
index rows, stats exclusions and manifest totals, and rejects non-finite,
constant, low-distinct or fill-dominated samples and any value outside the
physical domain (b0 >= 0, 0 <= r <= 1).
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

DATASET_ID = "nea_jeff40_proton_stable_mf6_kalbach_emission_spectrum_f64"
SERIES = {
    "b0": "jeff40_proton_mf6_mt5_kalbach_b0_emission_spectrum_f64",
    "r": "jeff40_proton_mf6_mt5_kalbach_precompound_fraction_r_f64",
}
NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))(?:[eEdD]?([+-]\d+)|[eEdD](\d+))?$")


def num(tok: str) -> float:
    t = tok.replace(" ", "")
    if t == "":
        return 0.0
    m = NUM.match(t)
    if not m:
        raise ValueError(f"bad numeric token {tok!r}")
    mant, exp_signed, exp_plain = m.groups()
    if exp_signed is None and exp_plain is None:
        v = float(mant)
    else:
        v = float(f"{mant}e{int(exp_signed if exp_signed is not None else exp_plain)}")
    if not math.isfinite(v):
        raise ValueError(f"non-finite token {tok!r}")
    return v


def ival(tok: str) -> int:
    return int(tok) if tok.strip() else 0


class Section:
    """All MF6/MT5 lines of one member, consumed by position."""

    def __init__(self, raw):
        self.rows: list[list[str]] = []
        self.mat = None
        after = None
        for line in io.TextIOWrapper(raw, encoding="latin-1", newline=None):
            s = line.rstrip("\r\n").ljust(80)
            mf, mt = s[70:72].strip(), s[72:75].strip()
            if mf == "6" and mt == "5":
                if self.mat is None:
                    self.mat = s[66:70].strip()
                elif after is not None:
                    raise ValueError("MF6/MT5 lines are not contiguous")
                self.rows.append([s[k:k + 11] for k in range(0, 66, 11)])
            elif self.mat is not None and after is None:
                after = (s[66:70].strip(), mf, mt)
        self.after = after
        self.pos = 0

    def line(self) -> list[str]:
        if self.pos >= len(self.rows):
            raise ValueError("MF6/MT5 exhausted before the structure was complete")
        r = self.rows[self.pos]
        self.pos += 1
        return r

    def record(self, nvals: int) -> list[str]:
        toks: list[str] = []
        for _ in range((nvals + 5) // 6):
            toks.extend(self.line())
        return toks[:nvals]


def rederive(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
        sec = Section(raw)
    if sec.mat is None:
        return {"member": member, "has": False}
    if sec.after != (sec.mat, "6", "0"):
        raise ValueError(f"{member}: MF6/MT5 not followed by SEND: {sec.after}")
    head = sec.line()
    nk = ival(head[4])
    b0: list[float] = []
    r: list[float] = []
    for _ in range(nk):
        c = sec.line()
        law, nr, np_ = ival(c[3]), ival(c[4]), ival(c[5])
        sec.record(2 * nr)
        sec.record(2 * np_)
        if law == 1:
            t = sec.line()
            lang, nr2, ne = ival(t[2]), ival(t[4]), ival(t[5])
            sec.record(2 * nr2)
            for _ in range(ne):
                lh = sec.line()
                nd, na, nw, nep = ival(lh[2]), ival(lh[3]), ival(lh[4]), ival(lh[5])
                body = sec.record(nw)
                if lang != 2:
                    continue
                w = na + 2
                if na < 1 or nw != nep * w:
                    raise ValueError(f"{member}: bad Kalbach LIST NA={na} NW={nw} NEP={nep}")
                prev = None
                for j in range(nep):
                    if j < nd:
                        continue
                    ep = num(body[j * w])
                    if prev is not None and ep < prev:
                        raise ValueError(f"{member}: E' decreases inside a LIST")
                    prev = ep
                    b0.append(num(body[j * w + 1]))
                    r.append(num(body[j * w + 2]))
        elif law in (2, 5):
            t = sec.line()
            sec.record(2 * ival(t[4]))
            for _ in range(ival(t[5])):
                lh = sec.line()
                sec.record(ival(lh[4]))
        elif law == 6:
            sec.line()
        elif law == 7:
            t = sec.line()
            sec.record(2 * ival(t[4]))
            for _ in range(ival(t[5])):
                t2 = sec.line()
                sec.record(2 * ival(t2[4]))
                for _ in range(ival(t2[5])):
                    t3 = sec.line()
                    sec.record(2 * ival(t3[4]))
                    sec.record(2 * ival(t3[5]))
        elif law not in (0, 3, 4):
            raise ValueError(f"{member}: unsupported LAW={law}")
    if sec.pos != len(sec.rows):
        raise ValueError(f"{member}: {len(sec.rows) - sec.pos} MF6/MT5 lines left after NK subsections")
    if any(v < 0.0 for v in b0):
        raise ValueError(f"{member}: negative b0")
    if any(not 0.0 <= v <= 1.0 for v in r):
        raise ValueError(f"{member}: r outside [0,1]")
    return {
        "member": member,
        "has": True,
        "mat": int(sec.mat),
        "nk": nk,
        "payload": {"b0": struct.pack(f"<{len(b0)}d", *b0), "r": struct.pack(f"<{len(r)}d", *r)},
    }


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
    by_key: dict[tuple[str, str], dict] = {}
    for row in rows:
        key = (row["series_id"], row["source_member"])
        if key in by_key:
            errors.append(f"duplicate index row {key}")
        by_key[key] = row

    expected_keep: list[str] = []
    expected_excl: dict[str, str] = {}
    seen: set[str] = set()
    per_series_vals = collections.Counter()
    per_series_specials = collections.Counter()
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(rederive, [(a.zip, m) for m in members]):
            m = res["member"]
            if not res["has"]:
                expected_excl[m] = "no_mf6_mt5"
                continue
            pl = res["payload"]
            n = len(pl["b0"]) // 8
            vals = {k: struct.unpack(f"<{len(v) // 8}d", v) for k, v in pl.items()}
            if len(vals["r"]) != n:
                raise ValueError(f"{m}: b0/r length mismatch")
            hashes = {k: hashlib.sha256(v).hexdigest() for k, v in pl.items()}
            if n < 1000:
                expected_excl[m] = "below_1000_kalbach_tuples"
                continue
            distinct = {k: len(set(pl[k][i:i + 8] for i in range(0, len(pl[k]), 8))) for k in pl}
            if min(distinct.values()) < 100:
                expected_excl[m] = "degenerate_lt_100_distinct"
                continue
            mode_share = {k: collections.Counter(pl[k][i:i + 8] for i in range(0, len(pl[k]), 8)).most_common(1)[0][1] / n
                          for k in pl}
            if max(mode_share.values()) >= 0.8:
                expected_excl[m] = "dominant_fill_ge_80pct"
                continue
            if any(h in seen for h in hashes.values()):
                expected_excl[m] = "duplicate_table"
                continue
            seen.update(hashes.values())
            expected_keep.append(m)
            for k, sid in SERIES.items():
                row = by_key.get((sid, m))
                if row is None:
                    errors.append(f"{m}/{k}: expected sample missing from index")
                    continue
                path = data_root / row["sample_path"]
                data = path.read_bytes() if path.is_file() else b""
                if data != pl[k]:
                    errors.append(f"{m}/{k}: sample bytes differ from independent re-derivation")
                    continue
                v = vals[k]
                if not all(math.isfinite(x) for x in v) or min(v) == max(v):
                    errors.append(f"{m}/{k}: non-finite or constant")
                checks = {
                    "value_count": n,
                    "sample_size_bytes": len(data),
                    "sha256": hashes[k],
                    "min": min(v),
                    "max": max(v),
                    "zero_count": sum(1 for x in v if x == 0.0),
                    "one_count": sum(1 for x in v if x == 1.0),
                    "distinct_count": distinct[k],
                    "mode_share": mode_share[k],
                    "mat": res["mat"],
                    "nk": res["nk"],
                    "kalbach_tuples": n,
                }
                for ck, cv in checks.items():
                    if row.get(ck) != cv:
                        errors.append(f"{m}/{k}: index {ck}={row.get(ck)!r} != re-derived {cv!r}")
                for ck, cv in (("dataset_id", DATASET_ID), ("numeric_kind", "float"), ("bit_width", 64),
                               ("float_format", "ieee754"), ("endianness", "little"), ("element_size_bytes", 8)):
                    if row.get(ck) != cv:
                        errors.append(f"{m}/{k}: index {ck}={row.get(ck)!r} expected {cv!r}")
                per_series_vals[k] += n
                per_series_specials[k] += checks["one_count" if k == "r" else "zero_count"]
            print(f"ok {m}: tuples={n} distinct_b0={distinct['b0']} distinct_r={distinct['r']} "
                  f"mode_share_b0={mode_share['b0']:.3f} mode_share_r={mode_share['r']:.3f}", flush=True)

    index_members = {k: sorted(m for (sid, m) in by_key if sid == SERIES[k]) for k in SERIES}
    for k in SERIES:
        if index_members[k] != sorted(expected_keep):
            errors.append(f"{k}: index members differ from re-derived selection: "
                          f"extra={sorted(set(index_members[k]) - set(expected_keep))} "
                          f"missing={sorted(set(expected_keep) - set(index_members[k]))}")
    if len(by_key) != len(rows) or any(sid not in SERIES.values() for (sid, _m) in by_key):
        errors.append("index has unexpected series ids or duplicates")

    stats = json.loads(Path(a.stats).read_text(encoding="utf-8"))
    stats_excl = {e["member"]: e["reason"] for e in stats.get("excluded", [])}
    if stats_excl != expected_excl:
        errors.append(f"stats exclusions differ from re-derived: {stats_excl} vs {expected_excl}")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    mseries = {s.get("id"): s for s in manifest.get("series", [])}
    grand_total = 0
    for k, sid in SERIES.items():
        srows = [r for r in rows if r["series_id"] == sid]
        series_dir = Path(a.samples_dir) / sid
        on_disk = sorted(p.name for p in series_dir.iterdir()) if series_dir.is_dir() else []
        if on_disk != sorted(Path(r["sample_path"]).name for r in srows):
            errors.append(f"{k}: sample directory contents differ from index")
        total_bytes = sum(r["sample_size_bytes"] for r in srows)
        total_values = sum(r["value_count"] for r in srows)
        grand_total += total_bytes
        sizes = sorted(r["value_count"] for r in srows)
        median = sizes[len(sizes) // 2] if sizes else 0
        if total_values < 10000 or median < 1000:
            errors.append(f"{k}: below floor total_values={total_values} median={median}")
        s = mseries.get(sid)
        if s is None or s.get("role") != "primary":
            errors.append(f"manifest lacks primary series {sid}")
        elif s.get("sample_count") != len(srows) or s.get("total_size_bytes") != total_bytes:
            errors.append(f"{k}: manifest sample_count={s.get('sample_count')} total_size_bytes={s.get('total_size_bytes')} "
                          f"!= realized {len(srows)} / {total_bytes}")
        print(json.dumps({"series": sid, "samples": len(srows), "total_values": total_values,
                          "total_bytes": total_bytes, "median_values": median,
                          ("one_fraction" if k == "r" else "zero_fraction"):
                              round(per_series_specials[k] / total_values, 4) if total_values else None},
                         sort_keys=True))
    if grand_total > 1_000_000_000:
        errors.append(f"primary output exceeds 1 GB: {grand_total}")
    print(json.dumps({"excluded": len(expected_excl),
                      "reasons": dict(collections.Counter(expected_excl.values()))}, sort_keys=True))
    if errors:
        for e in errors:
            print("ERROR", e)
        return 1
    print("verify_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
