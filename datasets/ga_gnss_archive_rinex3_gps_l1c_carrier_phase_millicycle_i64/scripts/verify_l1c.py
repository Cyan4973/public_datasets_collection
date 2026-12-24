#!/usr/bin/env python3
"""Independent verification for ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64.

Re-derives every sample with a second CRINEX 3 decoder, written separately from
the build decoder (datasets/igs_bkg_rinex3_gps_l1_doppler_i32/scripts/crxd1c.py)
and modelled literally on RNXCMP crx2rnx.c: a previous-epoch satellite table
(sattbl), a character-scanning field splitter (getdiff) and restoration of
*every* GPS observable, from which the L1C and C1C columns are then taken.
Python integers are unbounded, so no path assumes an int32 range; values are
packed as signed int64 ('<q').

Checks:
* byte equality of every sample with the re-derived int64 array;
* the per-series selection decision of every downloaded station-day (same
  thresholds and missing-value policy as the build);
* samples.jsonl fields, sample sizes, the per-sample segment table, and the
  manifest sample_count / total_size_bytes of each series;
* non-degeneracy: >= 1000 values, >= 4 satellites, >= 500 distinct values and
  a non-zero spread per sample; collection-wide checks that L1C exceeds the
  int32 range and C1C spans the GPS range interval.
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "ga_gnss_archive_rinex3_gps_l1c_carrier_phase_millicycle_i64"
DAY = (2025, 7, 1)
FILE_DAY = "20251820000"
SERIES = {
    "L1C": "gps_l1ca_carrier_phase_l1c_millicycle_i64",
    "C1C": "gps_l1ca_pseudorange_c1c_mm_i64",
}
MIN_VALUES = 1000
MIN_SATS = 4
MAX_ZERO_DIGIT_FRACTION = 0.3
C1C_MIN_MM = 15_000_000_000
C1C_MAX_MM = 35_000_000_000


class VerifyError(Exception):
    pass


def read_header(fh):
    first = fh.readline()
    if not first.startswith("3.0") or "CRINEX VERS   / TYPE" not in first:
        raise VerifyError("not CRINEX 3.0")
    fh.readline()
    ntype = {}
    gtypes = []
    cur = ""
    while True:
        line = fh.readline()
        if not line:
            raise VerifyError("no END OF HEADER")
        line = line.rstrip("\r\n")
        if "END OF HEADER" in line[60:]:
            break
        if line[60:79] == "SYS / # / OBS TYPES":
            if line[0] != " ":
                cur = line[0]
                ntype[cur] = int(line[3:6])
            if cur == "G":
                gtypes += line[7:58].split()
    if len(gtypes) != ntype.get("G", -1):
        raise VerifyError("GPS obs type count mismatch")
    return ntype, gtypes


def split_fields(line: str, n: int) -> list[str]:
    """crx2rnx getdiff(): n fields separated by single blanks; short lines pad blanks."""
    fields = []
    cur = []
    i = 0
    L = len(line)
    while len(fields) < n:
        if i >= L:
            fields.append("".join(cur))
            cur = []
            while len(fields) < n:
                fields.append("")
            break
        c = line[i]
        if c == " ":
            fields.append("".join(cur))
            cur = []
        else:
            cur.append(c)
        i += 1
    return fields


def derive(source, codes=("L1C", "C1C"), day=DAY):
    """Return {code: (values satellite-major, segments [[sat, offset, count], ...])}.

    ``source`` is a path or the gzip bytes of a CRINEX 3 file.
    """
    if isinstance(source, (bytes, bytearray)):
        fh_raw = gzip.GzipFile(fileobj=io.BytesIO(source))
    else:
        fh_raw = gzip.open(source, "rb")
    with fh_raw:
        fh = io.TextIOWrapper(fh_raw, encoding="latin-1", newline="\n")
        ntype, gtypes = read_header(fh)
        for c in codes:
            if c not in gtypes:
                raise VerifyError(f"G {c} not declared")
        kidx = {c: gtypes.index(c) for c in codes}
        ng = ntype["G"]
        old_text = ""
        old_sats: list[str] = []
        old_arcs: list = []
        out = {c: {} for c in codes}
        last_t = -1
        while True:
            dl = fh.readline()
            if not dl:
                break
            dl = dl.rstrip("\r\n")
            if dl.startswith("&"):
                continue
            if dl.startswith("\x1a"):
                break
            if dl.startswith(">"):
                while len(dl) > 31 and dl[31] not in "01":
                    rest = dl[32:].split()
                    nrec = int(rest[0]) if len(dl.rstrip()) > 29 and rest else 0
                    for _ in range(nrec):
                        if not fh.readline():
                            raise VerifyError("EOF in event")
                    dl = fh.readline()
                    while dl.startswith("&"):
                        dl = fh.readline()
                    if not dl:
                        break
                    dl = dl.rstrip("\r\n")
                    if not dl.startswith(">"):
                        raise VerifyError("event not followed by initialised epoch")
                if not dl:
                    break
                old_text = ""
                old_sats = []
                old_arcs = []
            buf = list(old_text)
            for i, c in enumerate(dl):
                if i < len(buf):
                    if c == "&":
                        buf[i] = " "
                    elif c != " ":
                        buf[i] = c
                else:
                    buf.append(" " if c == "&" else c)
            text = "".join(buf).rstrip(" ")
            if len(text) < 35 or text[0] != ">" or not text[31].isdigit():
                raise VerifyError(f"bad epoch {text[:40]!r}")
            nsat = int(text[32:35])
            sats = [text[41 + 3 * i:44 + 3 * i] for i in range(nsat)]
            if any(len(s) != 3 for s in sats):
                raise VerifyError("short satellite list")
            if not fh.readline():  # receiver clock line
                raise VerifyError("EOF before clock line")
            sattbl = [old_sats.index(s) if s in old_sats else -1 for s in sats]
            arcs_now = []
            ok_day = (int(text[2:6]), int(text[7:9]), int(text[10:12])) == day
            secs = int(text[13:15]) * 3600 + int(text[16:18]) * 60 + float(text[18:29])
            t = int(round(secs))
            emit = ok_day and abs(secs - t) <= 1e-3 and t % 30 == 0 and t > last_t
            for i, s in enumerate(sats):
                line = fh.readline()
                if not line:
                    raise VerifyError("EOF in satellite data")
                if s[0] not in ntype:
                    raise VerifyError("undeclared system")
                if s[0] != "G":
                    arcs_now.append(None)
                    continue
                fields = split_fields(line.rstrip("\r\n"), ng)
                prev = old_arcs[sattbl[i]] if sattbl[i] >= 0 else None
                cur = []
                for j, f in enumerate(fields):
                    if f == "":
                        cur.append(None)
                        continue
                    if len(f) >= 2 and f[1] == "&":
                        cur.append([int(f[0]), [int(f[2:])]])
                        continue
                    if prev is None or prev[j] is None:
                        raise VerifyError(f"{s}: difference without initialised arc")
                    arc_order, hist = prev[j]
                    order = min(len(hist), arc_order)
                    nh = [0] * (order + 1)
                    nh[order] = int(f)
                    for k in range(order - 1, -1, -1):
                        nh[k] = nh[k + 1] + hist[k]
                    cur.append([arc_order, nh])
                arcs_now.append(cur)
                if emit:
                    for c, k in kidx.items():
                        if cur[k] is not None:
                            out[c].setdefault(s, []).append(cur[k][1][0])
            if emit:
                last_t = t
            old_text, old_sats, old_arcs = text, sats, arcs_now
    result = {}
    for c in codes:
        values, segs = [], []
        for s in sorted(out[c], key=lambda z: int(z[1:])):
            segs.append([s, len(values), len(out[c][s])])
            values.extend(out[c][s])
        result[c] = (values, segs)
    return result


def decide(code: str, values: list[int], nsats: int) -> str:
    n = len(values)
    if n < MIN_VALUES:
        return "excluded_too_few_values"
    if nsats < MIN_SATS:
        return "excluded_too_few_satellites"
    if sum(1 for v in values if v % 10 == 0) / n > MAX_ZERO_DIGIT_FRACTION:
        return "excluded_coarse_lattice"
    if code == "C1C" and (min(values) < C1C_MIN_MM or max(values) > C1C_MAX_MM):
        return "excluded_implausible_range"
    return "kept"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir) if Path(args.data_dir).is_absolute() else Path(args.repo_root) / args.data_dir
    recipe = Path(args.recipe_dir)
    obs = root / "downloads" / DATASET_ID / "obs"
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    mseries = {s["id"]: s for s in manifest["series"]}
    for sid in SERIES.values():
        if sid not in mseries or mseries[sid]["role"] != "primary":
            raise SystemExit(f"FATAL: manifest must declare primary series {sid}")

    cols = None
    kept = []
    for line in open(recipe / "sources.tsv", encoding="utf-8"):
        f = line.rstrip("\n").split("\t")
        if cols is None:
            cols = f
            continue
        r = dict(zip(cols, f))
        if r["selection"] == "keep":
            kept.append(r)

    index = [json.loads(l) for l in open(root / "index" / DATASET_ID / "samples.jsonl", encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("FATAL: duplicate sample_path in samples.jsonl")
    segs_built = {}
    for l in open(root / "filtered" / DATASET_ID / "segments.jsonl", encoding="utf-8"):
        row = json.loads(l)
        segs_built[row["sample_path"]] = row["segments"]
    built_decisions = {}
    with open(root / "filtered" / DATASET_ID / "station_days.tsv", encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rec = dict(zip(hdr, line.rstrip("\n").split("\t")))
            built_decisions[rec["filename"]] = rec

    errors = 0
    expected_paths = set()
    totals = {c: [0, 0] for c in SERIES}  # samples, values
    gmin = {c: None for c in SERIES}
    gmax = {c: None for c in SERIES}
    for n, r in enumerate(kept, 1):
        fn = r["filename"]
        built = built_decisions.get(fn)
        if built is None:
            print(f"ERROR {fn} missing from station_days.tsv")
            errors += 1
            continue
        try:
            res = derive(obs / fn)
        except (VerifyError, ValueError, OSError, EOFError) as exc:
            for c in SERIES:
                if built.get(f"{c}_decision") == "kept":
                    print(f"ERROR build kept {c} of {fn} but verify cannot decode it: {exc}")
                    errors += 1
            continue
        for code, sid in SERIES.items():
            values, segs = res[code]
            decision = decide(code, values, len(segs))
            if built.get(f"{code}_decision") != decision:
                print(f"ERROR {fn} {code}: build decision {built.get(f'{code}_decision')!r} != verify {decision!r}")
                errors += 1
            if decision != "kept":
                continue
            nv = len(values)
            rel = f"samples/{DATASET_ID}/{sid}/2025182_{r['station']}.bin"
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                print(f"ERROR missing sample {rel}")
                errors += 1
                continue
            want = struct.pack(f"<{nv}q", *values)
            blob = (root / rel).read_bytes()
            if blob != want:
                print(f"ERROR byte mismatch {rel} (built {len(blob)} bytes, re-derived {len(want)})")
                errors += 1
                continue
            if segs != segs_built.get(rel):
                print(f"ERROR segment table mismatch {rel}")
                errors += 1
            want_row = {"dataset_id": DATASET_ID, "series_id": sid, "numeric_kind": "int", "bit_width": 64,
                        "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": 8 * nv,
                        "value_count": nv, "min": min(values), "max": max(values)}
            for k, v in want_row.items():
                if row.get(k) != v:
                    print(f"ERROR index field {k} for {rel}: {row.get(k)!r} != {v!r}")
                    errors += 1
            distinct = len(set(values))
            if len(segs) < MIN_SATS or distinct < 500 or max(values) == min(values):
                print(f"ERROR degenerate sample {rel}: sats={len(segs)} distinct={distinct}")
                errors += 1
            totals[code][0] += 1
            totals[code][1] += nv
            gmin[code] = min(values) if gmin[code] is None else min(gmin[code], min(values))
            gmax[code] = max(values) if gmax[code] is None else max(gmax[code], max(values))
        if n % 25 == 0:
            print(f"verified {n}/{len(kept)} station-days")

    extra = set(by_path) - expected_paths
    if extra:
        print(f"ERROR {len(extra)} index rows not re-derived, e.g. {sorted(extra)[:3]}")
        errors += 1
    for code, sid in SERIES.items():
        sdir = root / "samples" / DATASET_ID / sid
        on_disk = {f"samples/{DATASET_ID}/{sid}/{p.name}" for p in sdir.glob("*")} if sdir.exists() else set()
        in_index = {p for p, row in by_path.items() if row["series_id"] == sid}
        if on_disk != in_index:
            print(f"ERROR {sid}: sample directory does not match index ({len(on_disk)} files vs {len(in_index)} rows)")
            errors += 1
        ms = mseries[sid]
        if ms["sample_count"] != totals[code][0] or ms["total_size_bytes"] != 8 * totals[code][1]:
            print(f"ERROR manifest totals for {sid}: {ms['sample_count']}/{ms['total_size_bytes']} != "
                  f"realized {totals[code][0]}/{8 * totals[code][1]}")
            errors += 1
        if totals[code][0] < 20:
            print(f"ERROR {sid}: only {totals[code][0]} samples")
            errors += 1
        print(f"{sid}: samples={totals[code][0]} values={totals[code][1]} bytes={8 * totals[code][1]} "
              f"range={gmin[code]}..{gmax[code]}")
    if gmax["L1C"] is not None and max(abs(gmin["L1C"]), abs(gmax["L1C"])) <= 2 ** 31:
        print("ERROR L1C never leaves the int32 range: not a genuine 64-bit family")
        errors += 1
    if gmin["C1C"] is not None and (gmin["C1C"] > 21_000_000_000 or gmax["C1C"] < 24_000_000_000):
        print(f"ERROR C1C range {gmin['C1C']}..{gmax['C1C']} does not span the GPS range interval")
        errors += 1
    if errors:
        raise SystemExit(f"FATAL: {errors} verification errors")
    print("verify ok")


if __name__ == "__main__":
    main()
