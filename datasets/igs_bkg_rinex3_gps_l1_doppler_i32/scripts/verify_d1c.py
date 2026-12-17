#!/usr/bin/env python3
"""Independent verification for igs_bkg_rinex3_gps_l1_doppler_i32.

Re-derives every sample with a second CRINEX 3 decoder written separately from
scripts/crxd1c.py and modelled literally on crx2rnx.c: a previous-epoch
satellite table (sattbl), a character-scanning field splitter (getdiff), and
restoration of *every* GPS observable (not only D1C), from which the D1C
column is then taken. It then checks:

* byte equality of every sample with the re-derived int32 array;
* the selection decision of every candidate station-day (same thresholds,
  same missing-value policy: blank / untracked epochs skipped, off-day,
  off-grid and non-increasing epochs dropped);
* samples.jsonl fields, sample sizes, manifest sample_count/total_size_bytes;
* non-degeneracy: per sample >= 1000 values, >= 4 satellites, >= 500 distinct
  values, non-zero spread; collection-wide span of the Doppler range.
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import math
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "igs_bkg_rinex3_gps_l1_doppler_i32"
SERIES_ID = "gps_l1ca_doppler_d1c_mhz_i32"
YEAR = 2025
MIN_VALUES = 1000
COARSE_256_FRACTION = 0.6
COARSE_10_FRACTION = 0.3
MAX_ABS_MHZ = 10_000_000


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


def derive(path: Path, day: str):
    """Return (receiver-independent) D1C values satellite-major, plus segment list."""
    with gzip.open(path, "rt", encoding="latin-1", newline="\n") as fh:
        ntype, gtypes = read_header(fh)
        k_d1c = gtypes.index("D1C")
        ng = ntype["G"]
        old_text = ""
        old_sats: list[str] = []
        old_arcs: list = []           # per old satellite: list of per-field arcs (G only) or None
        out: dict[str, list[int]] = {}
        last_t = -1
        y, mo, d = (int(x) for x in day.split("-"))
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
                    nrec = int(rest[0]) if dl.rstrip() and len(dl.rstrip()) > 29 and rest else 0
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
            # text repair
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
            fh.readline()  # receiver clock line
            sattbl = [old_sats.index(s) if s in old_sats else -1 for s in sats]
            arcs_now = []
            ok_time = (int(text[2:6]), int(text[7:9]), int(text[10:12])) == (y, mo, d)
            secs = int(text[13:15]) * 3600 + int(text[16:18]) * 60 + float(text[18:29])
            t = int(round(secs))
            emit = ok_time and abs(secs - t) <= 1e-3 and t % 30 == 0 and t > last_t
            for i, s in enumerate(sats):
                line = fh.readline()
                if not line:
                    raise VerifyError("EOF in satellite data")
                if s[0] not in ntype:
                    raise VerifyError("undeclared system")
                if s[0] != "G":
                    arcs_now.append(None)
                    continue
                line = line.rstrip("\r\n")
                fields = split_fields(line, ng)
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
                if emit and cur[k_d1c] is not None:
                    out.setdefault(s, []).append(cur[k_d1c][1][0])
            if emit:
                last_t = t
            old_text, old_sats, old_arcs = text, sats, arcs_now
    values = []
    segs = []
    for s in sorted(out, key=lambda z: int(z[1:])):
        segs.append([s, len(values), len(out[s])])
        values.extend(out[s])
    return values, segs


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
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["role"] != "primary":
        raise SystemExit("FATAL: manifest must declare exactly one primary series " + SERIES_ID)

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

    expected_paths = set()
    errors = 0
    gmin, gmax = 0, 0
    total_values = 0
    excluded = {}
    for n, r in enumerate(kept, 1):
        day = (dt.date(YEAR, 1, 1) + dt.timedelta(days=int(r["doy"]) - 1)).isoformat()
        try:
            values, segs = derive(obs / r["filename"], day)
        except VerifyError as exc:
            excluded[r["filename"]] = f"decode_error: {exc}"
            continue
        nv = len(values)
        on256 = sum(1 for v in values if abs(v * 0.256 - round(v * 0.256)) <= 0.128 + 1e-9)
        zero10 = sum(1 for v in values if v % 10 == 0)
        if nv < MIN_VALUES:
            excluded[r["filename"]] = "too_few_values"
            continue
        if on256 / nv > COARSE_256_FRACTION:
            excluded[r["filename"]] = "coarse_1_256"
            continue
        if zero10 / nv > COARSE_10_FRACTION:
            excluded[r["filename"]] = "coarse_0_01"
            continue
        if max(abs(min(values)), abs(max(values))) > MAX_ABS_MHZ:
            excluded[r["filename"]] = "range"
            continue
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{YEAR}{r['doy']}_{r['station']}.bin"
        expected_paths.add(rel)
        row = by_path.get(rel)
        if row is None:
            print(f"ERROR missing sample {rel}")
            errors += 1
            continue
        blob = (root / rel).read_bytes()
        want = struct.pack(f"<{nv}i", *values)
        if blob != want:
            print(f"ERROR byte mismatch {rel} (built {len(blob)} bytes, re-derived {len(want)})")
            errors += 1
            continue
        if segs != segs_built.get(rel):
            print(f"ERROR segment table mismatch {rel}")
            errors += 1
        want_row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int", "bit_width": 32,
                    "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": 4 * nv,
                    "value_count": nv, "min": min(values), "max": max(values)}
        for k, v in want_row.items():
            if row.get(k) != v:
                print(f"ERROR index field {k} for {rel}: {row.get(k)!r} != {v!r}")
                errors += 1
        distinct = len(set(values))
        spread = max(values) - min(values)
        if len(segs) < 4 or distinct < 500 or spread <= 0:
            print(f"ERROR degenerate sample {rel}: sats={len(segs)} distinct={distinct} spread={spread}")
            errors += 1
        mean = sum(values) / nv
        sd = math.sqrt(sum((v - mean) ** 2 for v in values) / nv)
        if sd < 100_000:
            print(f"ERROR near-constant sample {rel}: sd={sd:.0f} mHz")
            errors += 1
        gmin, gmax = min(gmin, min(values)), max(gmax, max(values))
        total_values += nv
        if n % 100 == 0:
            print(f"verified {n}/{len(kept)}")

    extra = set(by_path) - expected_paths
    if extra:
        print(f"ERROR {len(extra)} index rows not re-derived, e.g. {sorted(extra)[:3]}")
        errors += 1
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).glob("*")}
    if on_disk != set(by_path):
        print(f"ERROR sample directory does not match index ({len(on_disk)} files vs {len(by_path)} rows)")
        errors += 1
    built_decisions = {}
    for i, line in enumerate(open(root / "filtered" / DATASET_ID / "station_days.tsv", encoding="utf-8")):
        f = line.rstrip("\n").split("\t")
        if i:
            built_decisions[f[2]] = f[4]
    for fn, why in excluded.items():
        if built_decisions.get(fn, "kept") == "kept":
            print(f"ERROR build kept {fn} but verify excludes it ({why})")
            errors += 1
    if series[0]["sample_count"] != len(index) or series[0]["total_size_bytes"] != 4 * total_values:
        print(f"ERROR manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != "
              f"realized {len(index)}/{4 * total_values}")
        errors += 1
    counts = sorted(r["value_count"] for r in index)
    if counts[len(counts) // 2] < 1000:
        print("ERROR median sample below 1000 values")
        errors += 1
    if gmin > -3_000_000 or gmax < 3_000_000:
        print(f"ERROR collection range {gmin}..{gmax} does not span the expected +/-3 kHz Doppler")
        errors += 1
    print(f"samples={len(index)} values={total_values} bytes={4 * total_values} range={gmin}..{gmax} "
          f"excluded={len(excluded)}")
    if errors:
        raise SystemExit(f"FATAL: {errors} verification errors")
    print("verify ok")


if __name__ == "__main__":
    main()
