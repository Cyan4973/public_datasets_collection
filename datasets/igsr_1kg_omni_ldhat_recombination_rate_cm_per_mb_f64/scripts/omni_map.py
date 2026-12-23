#!/usr/bin/env python3
"""Parser, download check and builder for the 1000 Genomes Phase 1 OMNI
LDhat genetic maps (technical/working/20130507_omni_recombination_rates).

Each per-population tar holds 22 gzip members ./<POP>/<POP>-<chr>-final.txt.gz
(chr 1..22). Each member is a tab-separated text table with the header
'Position(bp)  Rate(cM/Mb)  Map(cM)  Filtered' (tab separated; Position is
right-justified with leading spaces).

Primary output: the Rate(cM/Mb) column as little-endian IEEE-754 binary64,
one sample per member, in file (genomic) order, after the missing-value
policy:
  * rows with Filtered == 1 are dropped; their Rate must be exactly 0.0
    (the LDhat placeholder for filtered intervals), anything else is fatal;
  * the final row of each member is dropped: Rate on row i describes the
    interval [Position_i, Position_{i+1}) (checked against Map(cM)), so the
    terminal SNP carries no interval;
  * NaN, inf, negative rates, malformed rows, unsorted positions or a
    decreasing Map are fatal.

Subcommands:
  self-test                    synthetic-tar round trip
  check-tar <tar> <POP>        full semantic parse (used by download.sh)
  build <data_root>            write samples, index and build stats
"""
from __future__ import annotations

import gzip
import hashlib
import json
import math
import os
import re
import struct
import sys
import tarfile
import tempfile
from pathlib import Path

DATASET_ID = "igsr_1kg_omni_ldhat_recombination_rate_cm_per_mb_f64"
SERIES_ID = "rate_cm_per_mb_f64"
HEADER = ["Position(bp)", "Rate(cM/Mb)", "Map(cM)", "Filtered"]
CHROMS = list(range(1, 23))
TAR_NAME = "{pop}_omni_recombination_20130507.tar"
MAP_TOL_ABS = 1e-4  # cM; real files agree to ~3e-9 (12-significant-digit text)
REFERENCE_POP = "CEU"


def recipe_dir() -> Path:
    return Path(__file__).resolve().parent.parent


def load_populations() -> list[dict]:
    rows = []
    with open(recipe_dir() / "scripts" / "populations.tsv", encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def member_regex(pop: str) -> re.Pattern:
    return re.compile(r"^(?:\./)?" + pop + "/" + pop + r"-(\d+)-final\.txt\.gz$")


def parse_member_text(text: str, label: str) -> dict:
    """Parse one map table. Returns kept rates and counters; raises on violations."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if not lines:
        raise ValueError(f"{label}: empty member")
    if lines[0].split() != HEADER:
        raise ValueError(f"{label}: unexpected header {lines[0]!r}")
    body = lines[1:]
    if len(body) < 2:
        raise ValueError(f"{label}: fewer than 2 data rows")
    pos = []
    rate_txt = []
    rate = []
    cmap = []
    filt = []
    for n, line in enumerate(body, 2):
        f = line.split()
        if len(f) != 4:
            raise ValueError(f"{label}: line {n}: expected 4 fields, got {len(f)}: {line!r}")
        p = int(f[0])
        r = float(f[1])
        m = float(f[2])
        if f[3] not in ("0", "1"):
            raise ValueError(f"{label}: line {n}: Filtered {f[3]!r} not in {{0,1}}")
        if not math.isfinite(r) or r < 0.0:
            raise ValueError(f"{label}: line {n}: invalid rate {f[1]!r}")
        if not math.isfinite(m) or m < 0.0:
            raise ValueError(f"{label}: line {n}: invalid map {f[2]!r}")
        if pos and p <= pos[-1]:
            raise ValueError(f"{label}: line {n}: position {p} not increasing")
        if cmap and m < cmap[-1]:
            raise ValueError(f"{label}: line {n}: Map(cM) decreases")
        if f[3] == "1" and r != 0.0:
            raise ValueError(f"{label}: line {n}: Filtered=1 row with non-zero rate {f[1]!r}")
        pos.append(p)
        rate_txt.append(f[1])
        rate.append(r)
        cmap.append(m)
        filt.append(f[3] == "1")
    # Interval semantics check: Map[i+1]-Map[i] == Rate[i] * (Pos[i+1]-Pos[i]) / 1e6
    max_err = 0.0
    for i in range(len(pos) - 1):
        err = abs((cmap[i + 1] - cmap[i]) - rate[i] * (pos[i + 1] - pos[i]) / 1e6)
        if err > max_err:
            max_err = err
    if max_err > MAP_TOL_ABS:
        raise ValueError(f"{label}: Rate/Map interval consistency error {max_err} cM > {MAP_TOL_ABS}")
    kept = []
    kept_txt = []
    for i in range(len(pos) - 1):
        if not filt[i]:
            kept.append(rate[i])
            kept_txt.append(rate_txt[i])
    return {
        "rows": len(pos),
        "filtered_rows": sum(filt),
        "terminal_rate_text": rate_txt[-1],
        "terminal_filtered": filt[-1],
        "kept": kept,
        "kept_text": kept_txt,
        "kept_mask": [not filt[i] for i in range(len(pos) - 1)],
        "positions": pos,
        "first_position": pos[0],
        "last_position": pos[-1],
        "map_end_cm": cmap[-1],
        "map_interval_max_err_cm": max_err,
    }


def iter_tar_members(tar_path: Path, pop: str):
    """Yield (chrom, member_name, decoded_text) for the 22 autosome members; strict walk."""
    rx = member_regex(pop)
    seen = {}
    with tarfile.open(tar_path, "r:") as tf:
        for ti in tf:
            name = ti.name
            if ti.isdir():
                if name.rstrip("/") not in (".", pop, "./" + pop):
                    raise ValueError(f"{tar_path.name}: unexpected directory member {name!r}")
                continue
            if not ti.isfile():
                raise ValueError(f"{tar_path.name}: unexpected non-regular member {name!r}")
            mo = rx.match(name)
            if not mo:
                raise ValueError(f"{tar_path.name}: unexpected member {name!r}")
            chrom = int(mo.group(1))
            if chrom not in CHROMS:
                raise ValueError(f"{tar_path.name}: non-autosome member {name!r}")
            if chrom in seen:
                raise ValueError(f"{tar_path.name}: duplicate chromosome {chrom} ({name!r}, {seen[chrom]!r})")
            seen[chrom] = name
            raw = tf.extractfile(ti).read()
            if len(raw) != ti.size:
                raise ValueError(f"{tar_path.name}: short read for {name!r}")
            text = gzip.decompress(raw).decode("ascii")
            yield chrom, name, text
    missing = [c for c in CHROMS if c not in seen]
    if missing:
        raise ValueError(f"{tar_path.name}: missing autosome members {missing}")


def check_tar(tar_path: Path, pop: str) -> dict:
    summary = {"pop": pop, "members": 0, "rows": 0, "kept": 0, "filtered": 0}
    for chrom, name, text in iter_tar_members(tar_path, pop):
        res = parse_member_text(text, f"{pop}:{name}")
        if len(res["kept"]) < 1000:
            raise ValueError(f"{pop}:{name}: only {len(res['kept'])} kept rates (< 1000)")
        summary["members"] += 1
        summary["rows"] += res["rows"]
        summary["kept"] += len(res["kept"])
        summary["filtered"] += res["filtered_rows"]
    if summary["members"] != 22:
        raise ValueError(f"{pop}: {summary['members']} members, expected 22")
    return summary


def sample_relpath(pop: str, chrom: int) -> str:
    return f"samples/{DATASET_ID}/{SERIES_ID}/{pop}_chr{chrom:02d}.f64"


def build(data_root: Path) -> None:
    pops = load_populations()
    if len(pops) != 20:
        raise SystemExit(f"FATAL: populations.tsv lists {len(pops)} populations, expected 20")
    dl = data_root / "downloads" / DATASET_ID
    out_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = data_root / "index" / DATASET_ID
    flt_dir = data_root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, flt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("*.f64"):
        old.unlink()
    index_rows = []
    pop_stats = {}
    ref_maps: dict[int, dict[int, float]] = {}
    per_member_positions: dict[tuple[str, int], dict[int, float]] = {}
    totals = {"rows": 0, "filtered_rows": 0, "terminal_rows": 0, "kept": 0, "kept_zero": 0, "text_roundtrip_mismatch": 0}
    for prow in pops:
        pop = prow["pop"]
        tar_path = dl / TAR_NAME.format(pop=pop)
        if not tar_path.is_file() or tar_path.stat().st_size != int(prow["tar_bytes"]):
            raise SystemExit(f"FATAL: missing or wrong-size {tar_path}; run download.sh")
        ps = {"samples": 0, "kept": 0, "distinct_sum": 0, "rows": 0, "filtered_rows": 0, "kept_zero": 0, "repeat_prev": 0}
        for chrom, name, text in iter_tar_members(tar_path, pop):
            res = parse_member_text(text, f"{pop}:{name}")
            kept = res["kept"]
            if len(kept) < 1000:
                raise SystemExit(f"FATAL: {pop}:{name}: only {len(kept)} kept rates")
            payload = struct.pack(f"<{len(kept)}d", *kept)
            stored = struct.unpack(f"<{len(kept)}d", payload)
            rel = sample_relpath(pop, chrom)
            tmp = data_root / (rel + ".tmp")
            with open(tmp, "wb") as fh:
                fh.write(payload)
            os.replace(tmp, data_root / rel)
            distinct = len(set(stored))
            zeros = sum(1 for v in stored if v == 0.0)
            repeats = sum(1 for a, b in zip(stored, stored[1:]) if a == b)
            mismatch = sum(1 for t, v in zip(res["kept_text"], stored) if repr(v) != t)
            top_share = max_value_share(stored)
            if distinct < 100 or top_share >= 0.5:
                raise SystemExit(f"FATAL: {pop}:{name}: degenerate (distinct={distinct}, top share={top_share:.3f})")
            index_rows.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(payload),
                "value_count": len(kept),
                "population": pop,
                "chromosome": chrom,
                "source_member": name,
                "source_rows": res["rows"],
                "filtered_rows_dropped": res["filtered_rows"],
                "terminal_row_dropped": 1,
                "min": min(stored),
                "max": max(stored),
                "distinct_values": distinct,
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
            # Cross-population near-duplicate probe vs the reference population.
            # Key on the kept-interval start positions.
            kept_pos = [p for p, keep in zip(res["positions"][:-1], res["kept_mask"]) if keep]
            if pop == REFERENCE_POP:
                ref_maps[chrom] = dict(zip(kept_pos, stored))
            else:
                per_member_positions[(pop, chrom)] = dict(zip(kept_pos, stored))
            ps["samples"] += 1
            ps["kept"] += len(kept)
            ps["distinct_sum"] += distinct
            ps["rows"] += res["rows"]
            ps["filtered_rows"] += res["filtered_rows"]
            ps["kept_zero"] += zeros
            totals["rows"] += res["rows"]
            totals["filtered_rows"] += res["filtered_rows"]
            totals["terminal_rows"] += 1
            totals["kept"] += len(kept)
            totals["kept_zero"] += zeros
            totals["text_roundtrip_mismatch"] += mismatch
            ps["repeat_prev"] += repeats
        if ps["samples"] != 22:
            raise SystemExit(f"FATAL: {pop}: {ps['samples']} samples, expected 22")
        ps["mean_per_chrom_distinct_share"] = round(ps["distinct_sum"] / ps["kept"], 4)
        ps["repeat_prev_share"] = round(ps["repeat_prev"] / ps["kept"], 4)
        ps["kept_zero_share"] = round(ps["kept_zero"] / ps["kept"], 5)
        pop_stats[pop] = ps
    # Cross-population comparison vs CEU on shared interval-start positions.
    for (pop, chrom), m in per_member_positions.items():
        ref = ref_maps.get(chrom, {})
        shared = [p for p in m if p in ref]
        same = sum(1 for p in shared if m[p] == ref[p])
        st = pop_stats[pop]
        st["shared_pos_vs_ceu"] = st.get("shared_pos_vs_ceu", 0) + len(shared)
        st["identical_rate_at_shared_vs_ceu"] = st.get("identical_rate_at_shared_vs_ceu", 0) + same
    for pop, st in pop_stats.items():
        if pop == REFERENCE_POP:
            continue
        st["shared_pos_share_vs_ceu"] = round(st["shared_pos_vs_ceu"] / st["kept"], 4)
        st["identical_share_at_shared_vs_ceu"] = round(st["identical_rate_at_shared_vs_ceu"] / max(1, st["shared_pos_vs_ceu"]), 5)
    hashes = [r["sha256"] for r in index_rows]
    if len(set(hashes)) != len(hashes):
        raise SystemExit("FATAL: byte-identical samples across populations/chromosomes")
    index_rows.sort(key=lambda r: (r["population"], r["chromosome"]))
    with open(idx_dir / "samples.jsonl.tmp", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(idx_dir / "samples.jsonl.tmp", idx_dir / "samples.jsonl")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "samples": len(index_rows),
        "total_values": sum(counts),
        "total_bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "value_count_min": counts[0],
        "value_count_median": counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2,
        "value_count_max": counts[-1],
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
        "totals": totals,
        "populations": pop_stats,
    }
    with open(flt_dir / "build_stats.json", "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=True)
        fh.write("\n")
    print(json.dumps({k: v for k, v in stats.items() if k != "populations"}, sort_keys=True))
    for pop, st in sorted(pop_stats.items()):
        print(f"pop={pop} samples={st['samples']} kept={st['kept']} filtered={st['filtered_rows']} "
              f"distinct_share={st['mean_per_chrom_distinct_share']} repeat_prev={st['repeat_prev_share']} "
              f"zero_share={st['kept_zero_share']} shared_pos_vs_ceu={st.get('shared_pos_share_vs_ceu', '-')} "
              f"identical_at_shared_vs_ceu={st.get('identical_share_at_shared_vs_ceu', '-')}")


def max_value_share(values) -> float:
    counts: dict[float, int] = {}
    for v in values:
        counts[v] = counts.get(v, 0) + 1
    return max(counts.values()) / len(values)


# ---------------------------------------------------------------- self-test

def synth_member(rng_seed: int, n: int, chrom: int) -> tuple[str, list[float]]:
    import random
    rnd = random.Random(rng_seed)
    lines = ["Position(bp)\tRate(cM/Mb)\tMap(cM)\tFiltered"]
    p = 700000 + chrom
    m = 0.0
    expected = []
    for i in range(n):
        last = i == n - 1
        filtered = (300 <= i < 320)
        if filtered or last:
            r_txt = "0.0"
        elif i % 7 == 0:
            r_txt = "8.15950036478e-05"
        else:
            r_txt = repr(round(rnd.uniform(0, 50), 9))
        r = float(r_txt)
        lines.append(f"{p:>9d}\t{r_txt}\t{repr(m)}\t{1 if filtered else 0}")
        if not filtered and not last:
            expected.append(r)
        step = rnd.randint(100, 5000)
        m = m + r * step / 1e6
        p += step
    return "\n".join(lines) + "\n", expected


def self_test() -> None:
    import io
    with tempfile.TemporaryDirectory(prefix="omni_selftest_") as td:
        tdp = Path(td)
        tar_path = tdp / TAR_NAME.format(pop="XYZ")
        expected = {}
        with tarfile.open(tar_path, "w", format=tarfile.USTAR_FORMAT) as tf:
            for chrom in reversed(CHROMS):
                text, exp = synth_member(chrom, 1500, chrom)
                expected[chrom] = exp
                gz = gzip.compress(text.encode("ascii"))
                ti = tarfile.TarInfo(f"./XYZ/XYZ-{chrom}-final.txt.gz")
                ti.size = len(gz)
                tf.addfile(ti, io.BytesIO(gz))
        summary = check_tar(tar_path, "XYZ")
        assert summary["members"] == 22, summary
        for chrom, name, text in iter_tar_members(tar_path, "XYZ"):
            res = parse_member_text(text, name)
            assert res["kept"] == expected[chrom], chrom
            assert len(res["kept"]) == 1500 - 20 - 1
            assert res["filtered_rows"] == 20
        # Negative cases.
        bad_text, _ = synth_member(1, 1500, 1)
        lines = bad_text.split("\n")
        f = lines[310].split("\t"); f[1] = "0.5"; lines[310] = "\t".join(f)
        try:
            parse_member_text("\n".join(lines), "bad")
        except ValueError:
            pass
        else:
            raise AssertionError("Filtered=1 non-zero rate not rejected")
        lines = bad_text.split("\n")
        f = lines[50].split("\t"); f[1] = "nan"; lines[50] = "\t".join(f)
        try:
            parse_member_text("\n".join(lines), "bad")
        except ValueError:
            pass
        else:
            raise AssertionError("NaN rate not rejected")
        lines = bad_text.split("\n")
        f = lines[50].split("\t"); f[1] = repr(float(f[1]) + 10.0); lines[50] = "\t".join(f)
        try:
            parse_member_text("\n".join(lines), "bad")
        except ValueError:
            pass
        else:
            raise AssertionError("Rate/Map inconsistency not rejected")
        tar2 = tdp / "missing.tar"
        with tarfile.open(tar2, "w", format=tarfile.USTAR_FORMAT) as tf:
            for chrom in CHROMS[:-1]:
                text, _ = synth_member(chrom, 1200, chrom)
                gz = gzip.compress(text.encode("ascii"))
                ti = tarfile.TarInfo(f"./XYZ/XYZ-{chrom}-final.txt.gz")
                ti.size = len(gz)
                tf.addfile(ti, io.BytesIO(gz))
        try:
            check_tar(tar2, "XYZ")
        except ValueError:
            pass
        else:
            raise AssertionError("missing chromosome not rejected")
    print("omni_map self-test ok")


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print(__doc__)
        return 2
    cmd = argv[1]
    if cmd == "self-test":
        self_test()
    elif cmd == "check-tar":
        s = check_tar(Path(argv[2]), argv[3])
        print(f"check_tar ok pop={s['pop']} members={s['members']} rows={s['rows']} kept={s['kept']} filtered={s['filtered']}")
    elif cmd == "build":
        build(Path(argv[2]))
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv))
    except ValueError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
