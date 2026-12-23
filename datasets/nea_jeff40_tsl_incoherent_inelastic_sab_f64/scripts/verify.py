#!/usr/bin/env python3
"""Independent verifier for nea_jeff40_tsl_incoherent_inelastic_sab_f64.

Re-derives every sample from the downloaded zip with a separate token-stream
ENDF reader (no code shared with build.py / endf_tsl.py), re-applies the same
selection policy (LLN=0, LASYM=0, first-of-identical-tables), and checks that
sample bytes, index rows, stats and manifest totals all agree.  Rejects
non-finite, constant or structurally degenerate tables.
"""
from __future__ import annotations

import argparse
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

DATASET_ID = "nea_jeff40_tsl_incoherent_inelastic_sab_f64"
SERIES_ID = "jeff40_tsl_mf7_mt4_sab_first_temperature_f64"
NUM = re.compile(r"^([+-]?(?:\d+\.?\d*|\.\d+))(?:[eEdD]?([+-]\d+)|[eEdD](\d+))?$")


def num(tok: str) -> float:
    t = tok.replace(" ", "")
    if t == "":
        return 0.0
    m = NUM.match(t)
    if not m:
        raise ValueError(f"bad numeric token {tok!r}")
    mant, exp_signed, exp_plain = m.groups()
    exp = int(exp_signed) if exp_signed is not None else (int(exp_plain) if exp_plain is not None else 0)
    text = f"{mant}e{exp}" if (exp_signed is not None or exp_plain is not None) else mant
    v = float(text)
    if not math.isfinite(v):
        raise ValueError(f"non-finite token {tok!r}")
    return v


class Mt4Lines:
    """Forward-only reader over the MF7/MT4 lines (data fields = six 11-char tokens)."""

    def __init__(self, raw):
        self._lines = io.TextIOWrapper(raw, encoding="ascii", newline=None)
        self.mat = None
        self._first = None
        for line in self._lines:
            s = line.rstrip("\r\n").ljust(80)
            if s[70:72].strip() == "7" and s[72:75].strip() == "4":
                self.mat = s[66:70].strip()
                self._first = s
                break

    def line(self) -> list[str]:
        if self._first is not None:
            s, self._first = self._first, None
        else:
            s = next(self._lines, None)
            if s is None:
                raise ValueError("end of file inside MF7/MT4")
            s = s.rstrip("\r\n").ljust(80)
            if s[70:72].strip() != "7" or s[72:75].strip() != "4" or s[66:70].strip() != self.mat:
                raise ValueError("MF7/MT4 ended before the structure was complete")
        return [s[k:k + 11] for k in range(0, 66, 11)]

    def record(self, nvals: int) -> list[str]:
        toks: list[str] = []
        for _ in range((nvals + 5) // 6):
            toks.extend(self.line())
        return toks[:nvals]


def rederive(args: tuple[str, str]) -> dict:
    zip_path, member = args
    with zipfile.ZipFile(zip_path) as zf, zf.open(member) as raw:
        rd = Mt4Lines(raw)
        if rd.mat is None:
            return {"member": member, "has_mt4": False}

        def ival(tok: str) -> int:
            return int(tok) if tok.strip() else 0

        head = rd.line()
        lasym = ival(head[4])
        blist = rd.line()
        lln, ni = ival(blist[2]), ival(blist[4])
        rd.record(ni)
        tab2 = rd.line()
        nr_b, nb = ival(tab2[4]), ival(tab2[5])
        rd.record(2 * nr_b)
        out = bytearray()
        temps = set()
        count = 0
        for _ in range(nb):
            h = rd.line()
            temps.add(num(h[0]))
            lt, nr, np_ = ival(h[2]), ival(h[4]), ival(h[5])
            rd.record(2 * nr)
            pairs = rd.record(2 * np_)
            out += struct.pack(f"<{np_}d", *(num(x) for x in pairs[1::2]))
            count += np_
            for _ in range(lt):
                lh = rd.line()
                rd.record(ival(lh[4]))
        mat = int(rd.mat)
    if len(temps) != 1:
        raise ValueError(f"{member}: first-temperature TAB1 records disagree on T0: {temps}")
    return {
        "member": member,
        "has_mt4": True,
        "mat": mat,
        "lasym": lasym,
        "lln": lln,
        "temperature_k": temps.pop(),
        "n_beta": nb,
        "count": count,
        "payload": bytes(out),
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

    members = [x.strip() for x in Path(a.members).read_text(encoding="ascii").splitlines() if x.strip()]
    with zipfile.ZipFile(a.zip) as zf:
        top = sorted(n for n in zf.namelist() if "/" not in n)
    if top != sorted(members):
        errors.append("zip top-level members differ from pinned list")

    rows = [json.loads(line) for line in Path(a.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    by_member = {r["source_member"]: r for r in rows}
    if len(by_member) != len(rows):
        errors.append("duplicate source_member in index")

    expected_keep: list[str] = []
    expected_excl: dict[str, str] = {}
    seen: dict[str, str] = {}
    with concurrent.futures.ProcessPoolExecutor(a.jobs) as pool:
        for res in pool.map(rederive, [(a.zip, m) for m in sorted(members)]):
            m = res["member"]
            if not res["has_mt4"]:
                expected_excl[m] = "no_mf7_mt4"
                continue
            if res["lln"] != 0:
                expected_excl[m] = "lln_1_stores_ln_S"
                continue
            if res["lasym"] != 0:
                expected_excl[m] = "lasym_nonzero_asymmetric_table"
                continue
            h = hashlib.sha256(res["payload"]).hexdigest()
            if h in seen:
                expected_excl[m] = "duplicate_table"
                continue
            seen[h] = m
            expected_keep.append(m)
            row = by_member.get(m)
            if row is None:
                errors.append(f"{m}: expected sample missing from index")
                continue
            path = data_root / row["sample_path"]
            data = path.read_bytes() if path.is_file() else b""
            if data != res["payload"]:
                errors.append(f"{m}: sample bytes differ from independent re-derivation")
                continue
            n = len(data) // 8
            vals = struct.unpack(f"<{n}d", data)
            if not all(math.isfinite(v) for v in vals):
                errors.append(f"{m}: non-finite value")
            distinct = len(set(vals))
            if n < 1000 or distinct < 100 or min(vals) == max(vals):
                errors.append(f"{m}: degenerate (n={n}, distinct={distinct})")
            checks = {
                "value_count": n,
                "sample_size_bytes": len(data),
                "sha256": h,
                "min": min(vals),
                "max": max(vals),
                "zero_count": sum(1 for v in vals if v == 0.0),
                "mat": res["mat"],
                "lasym": 0,
                "lln": 0,
                "n_beta": res["n_beta"],
                "temperature_k": res["temperature_k"],
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    errors.append(f"{m}: index {k}={row.get(k)!r} != re-derived {v!r}")
            for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                         ("bit_width", 64), ("float_format", "ieee754"), ("endianness", "little"),
                         ("element_size_bytes", 8)):
                if row.get(k) != v:
                    errors.append(f"{m}: index {k}={row.get(k)!r} expected {v!r}")
            print(f"ok {m}: values={n} distinct={distinct}", flush=True)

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
        errors.append(f"stats exclusions differ from re-derived: {stats_excl} vs {expected_excl}")

    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    total_values = sum(r["value_count"] for r in rows)
    sizes = sorted(r["value_count"] for r in rows)
    median = sizes[len(sizes) // 2] if sizes else 0
    if total_values < 10000 or median < 1000:
        errors.append(f"below floor: total_values={total_values} median={median}")
    if total_bytes > 1_000_000_000:
        errors.append(f"primary output exceeds 1 GB: {total_bytes}")
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest.get("series", []) if s.get("id") == SERIES_ID]
    if len(series) != 1:
        errors.append("manifest must declare exactly one primary series with the expected id")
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
        for e in errors:
            print("ERROR", e)
        return 1
    print("verify_ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
