#!/usr/bin/env python3
"""MAVEN NGIMS L1B osnb orbit CSV -> raw little-endian uint32 COUNTS samples.

Commands:
  plan             write a curl --config for missing/partial files; promote
                   complete .part files whose size matches files.tsv and whose
                   bytes pass the semantic decode
  check-downloads  validate every downloaded CSV (size, header, 36 fields,
                   label record count, integral COUNTS within uint32)
  build            emit one raw little-endian uint32 sample per orbit file

Pure standard library.  Row/file policy (shared with verify_ngims.py):
  * the header must be exactly HEADER (36 lower-case PDS4 field names, CRLF,
    276 bytes = label Header object_length); columns are located by name;
  * every record must have 36 comma-separated fields; the record count must
    equal the label Table_Delimited records;
  * COUNTS must match ^[0-9]+$ and be <= 4294967295; a blank COUNTS is
    dropped and counted (more than 1% of a file's rows is fatal); a sign,
    decimal point, exponent or other text is fatal;
  * FOCUS_MODE must be 'csn' or 'osnb', MULTIPLIER must be '2' and FILAMENT
    must be '2' on every row.  A file violating this (a different detector
    multiplier, filament or tuning mode anywhere in it) is EXCLUDED whole
    and listed in ingest_stats; never mixed.  More than MAX_EXCLUDED_FRACTION
    of the pinned files excluded is fatal;
  * periapsis-pass check: the minimum ALT_IAU over the file must be below
    MAX_PERIAPSIS_ALT_KM (500 km).  The osnb collection also holds
    high-altitude (~4,300-6,000 km) background passes, a different count
    regime; they are dropped from files.tsv (select_files.py
    HIGH_ALTITUDE_TIDS) and any such file reaching build is fatal;
  * kept rows are written in file (time) order: csn and osnb integrations
    interleaved exactly as the instrument cycled through them.
"""
import argparse
import hashlib
import json
import os
import re
import sys
from array import array
from pathlib import Path

DATASET_ID = "nasa_pds_maven_ngims_l1b_neutral_counts_u32"
SERIES_ID = "ngims_l1b_neutral_counts_u32"
BASE_URL = "https://atmos.nmsu.edu/PDS/data/PDS4/MAVEN/ngims_bundle/l1b"
COLUMNS = ("t_utc,t_unix,t_sclk_raw,t_sclk_cor,t_tid,tid,umkid,orbit,focus_mode,multiplier,"
           "filament,temperature_s,mass,counts,cps_raw,cps_raw_bkgd,cps_dt,cps_dt_bkgd,bkgd,"
           "alt_iau,vsc_iau,ram1,ram2_rot_angle,sol_lon,sol_lat,lst,x_iau,y_iau,z_iau,vx_iau,"
           "vy_iau,vz_iau,lat,long,sza,quality").split(",")
HEADER = (",".join(COLUMNS) + "\r\n").encode("ascii")
NFIELDS = len(COLUMNS)
COUNTS_RE = re.compile(rb"^[0-9]+$")
U32_MAX = 4294967295
MAX_BLANK_FRACTION = 0.01
MAX_EXCLUDED_FRACTION = 0.10
MIN_VALUES = 1000
MIN_DISTINCT = 100
KEEP_MODES = (b"csn", b"osnb")
KEEP_MULTIPLIER = b"2"
KEEP_FILAMENT = b"2"
MAX_PERIAPSIS_ALT_KM = 500.0


class RecipeError(Exception):
    pass


class ExcludedFile(Exception):
    """File is well formed but outside the homogeneity policy."""


def read_inventory(path):
    rows = []
    with open(path, encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for ln in fh:
            if not ln.strip():
                continue
            r = dict(zip(hdr, ln.rstrip("\n").split("\t")))
            for k in ("inv_pos", "tid", "size_bytes", "records", "header_bytes"):
                r[k] = int(r[k])
            rows.append(r)
    if not rows:
        raise RecipeError("empty inventory")
    return rows


def file_url(row):
    return f"{BASE_URL}/{row['dir']}/{row['file']}"


def sample_name(row):
    # mvn_ngi_l1b_osnb-18712_20160201T013651_v09_r01.csv -> ...T013651.u32
    stem = row["file"][:-4]
    return re.sub(r"_v\d\d_r\d\d$", "", stem) + ".u32"


def decode_csv(raw, row):
    """Return (payload bytes LE uint32, stats).  RecipeError = fatal, ExcludedFile = skip."""
    name = row["file"]
    if not raw.startswith(HEADER) or len(HEADER) != row["header_bytes"]:
        raise RecipeError(f"{name}: unexpected header {raw[:300]!r}")
    if not raw.endswith(b"\r\n"):
        raise RecipeError(f"{name}: file does not end with CRLF")
    body = raw[len(HEADER):-2].split(b"\r\n")
    if len(body) != row["records"]:
        raise RecipeError(f"{name}: {len(body)} records != label {row['records']}")
    ic = COLUMNS.index("counts")
    im = COLUMNS.index("focus_mode")
    imul = COLUMNS.index("multiplier")
    ifil = COLUMNS.index("filament")
    iorb = COLUMNS.index("orbit")
    itid = COLUMNS.index("tid")
    ialt = COLUMNS.index("alt_iau")
    min_alt = None
    out = array("I")
    if out.itemsize != 4:
        raise RecipeError("array('I') is not 4 bytes on this platform")
    blank = 0
    modes = {}
    policy_violations = {}
    orbits = set()
    tids = set()
    for i, line in enumerate(body):
        f = line.split(b",")
        if len(f) != NFIELDS:
            raise RecipeError(f"{name}: record {i} has {len(f)} fields")
        mode = f[im]
        modes[mode.decode("ascii", "replace")] = modes.get(mode.decode("ascii", "replace"), 0) + 1
        if mode not in KEEP_MODES or f[imul] != KEEP_MULTIPLIER or f[ifil] != KEEP_FILAMENT:
            key = f"{mode.decode('ascii', 'replace')}/m{f[imul].decode('ascii', 'replace')}/f{f[ifil].decode('ascii', 'replace')}"
            policy_violations[key] = policy_violations.get(key, 0) + 1
        orbits.add(f[iorb])
        tids.add(f[itid])
        a_s = f[ialt].strip()
        if a_s:
            a_v = float(a_s)
            if min_alt is None or a_v < min_alt:
                min_alt = a_v
        c = f[ic]
        if not c:
            blank += 1
            continue
        if not COUNTS_RE.match(c):
            raise RecipeError(f"{name}: record {i} non-integral COUNTS {c!r}")
        v = int(c)
        if v > U32_MAX:
            raise RecipeError(f"{name}: record {i} COUNTS {v} exceeds uint32")
        out.append(v)
    if tids != {str(row["tid"]).encode()}:
        raise RecipeError(f"{name}: TID column {sorted(tids)[:5]} != file-name TID {row['tid']}")
    if min_alt is None or min_alt >= MAX_PERIAPSIS_ALT_KM:
        raise RecipeError(f"{name}: not a periapsis pass (min alt_iau {min_alt} km)")
    if policy_violations:
        raise ExcludedFile(f"{name}: rows outside csn|osnb/multiplier 2/filament 2: {policy_violations}")
    if blank > MAX_BLANK_FRACTION * len(body):
        raise RecipeError(f"{name}: {blank} blank COUNTS rows of {len(body)}")
    n = len(out)
    if n < MIN_VALUES:
        raise RecipeError(f"{name}: only {n} kept values")
    distinct = len(set(out))
    if distinct < MIN_DISTINCT:
        raise RecipeError(f"{name}: degenerate ({distinct} distinct values)")
    if sys.byteorder != "little":
        out.byteswap()
    payload = out.tobytes()
    if sys.byteorder != "little":
        out.byteswap()
    mean = sum(out) / n
    stats = {
        "file": name, "tid": row["tid"], "records": len(body), "kept": n,
        "blank_counts_rows": blank, "focus_mode_rows": modes,
        "orbits": sorted(int(o) for o in orbits),
        "min_alt_km": round(min_alt, 3),
        "min": min(out), "max": max(out), "mean": round(mean, 3), "distinct": distinct,
        "zero_fraction": round(sum(1 for x in out if x == 0) / n, 6),
        "gt_65535_fraction": round(sum(1 for x in out if x > 65535) / n, 6),
    }
    return payload, stats


def cmd_plan(a):
    rows = read_inventory(a.inventory)
    d = Path(a.downloads) / "csv"
    d.mkdir(parents=True, exist_ok=True)
    pending = []
    for r in rows:
        final = d / r["file"]
        part = d / (r["file"] + ".part")
        if final.exists():
            if final.stat().st_size == r["size_bytes"]:
                continue
            print(f"removing wrong-size {final.name}")
            final.unlink()
        if part.exists():
            sz = part.stat().st_size
            if sz == r["size_bytes"]:
                try:
                    decode_csv(part.read_bytes(), r)
                except ExcludedFile as e:
                    print(f"note (kept for build-time exclusion): {e}")
                except RecipeError as e:
                    print(f"removing {part.name}: {e}")
                    part.unlink()
                    pending.append(r)
                    continue
                part.rename(final)
                continue
            if sz > r["size_bytes"]:
                print(f"removing oversized {part.name}")
                part.unlink()
        pending.append(r)
    with open(a.config, "w", encoding="utf-8") as fh:
        for r in pending:
            fh.write(f'url = "{file_url(r)}"\n')
            fh.write(f'output = "{d / (r["file"] + ".part")}"\n')
    print(f"plan: {len(rows) - len(pending)} complete, {len(pending)} pending")


def cmd_check_downloads(a):
    rows = read_inventory(a.inventory)
    d = Path(a.downloads) / "csv"
    excluded = 0
    for k, r in enumerate(rows, 1):
        p = d / r["file"]
        if not p.is_file():
            raise RecipeError(f"missing download {r['file']}")
        if p.stat().st_size != r["size_bytes"]:
            raise RecipeError(f"{r['file']}: size {p.stat().st_size} != pinned {r['size_bytes']}")
        try:
            _, st = decode_csv(p.read_bytes(), r)
            msg = f"kept={st['kept']} max={st['max']}"
        except ExcludedFile as e:
            excluded += 1
            msg = f"EXCLUDED {e}"
        if k % 25 == 0 or k == len(rows) or msg.startswith("EXCLUDED"):
            print(f"checked {k}/{len(rows)} {r['file']} {msg}")
    if excluded > MAX_EXCLUDED_FRACTION * len(rows):
        raise RecipeError(f"{excluded} of {len(rows)} files excluded by the homogeneity policy")
    print(f"check-downloads ok: {len(rows)} files, {excluded} excluded by policy")


def cmd_build(a):
    root = Path(a.data_root)
    rows = read_inventory(a.inventory)
    dl = root / "downloads" / DATASET_ID / "csv"
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    idir = root / "index" / DATASET_ID
    fdir = root / "filtered" / DATASET_ID
    for p in (sdir, idir, fdir):
        p.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.u32"):
        old.unlink()
    index_rows, stats_all, excluded = [], [], []
    for k, r in enumerate(rows, 1):
        p = dl / r["file"]
        if not p.is_file() or p.stat().st_size != r["size_bytes"]:
            raise RecipeError(f"missing or wrong-size download {r['file']}")
        raw = p.read_bytes()
        try:
            payload, st = decode_csv(raw, r)
        except ExcludedFile as e:
            excluded.append({"file": r["file"], "reason": str(e)})
            print(f"[{k}/{len(rows)}] EXCLUDED {e}")
            continue
        out = sdir / sample_name(r)
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        st["source_sha256"] = hashlib.sha256(raw).hexdigest()
        st["sample_sha256"] = hashlib.sha256(payload).hexdigest()
        stats_all.append(st)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": str(out.relative_to(root)),
            "numeric_kind": "uint",
            "bit_width": 32,
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": st["kept"],
            "source_file": r["file"],
            "source_url": file_url(r),
            "source_size_bytes": r["size_bytes"],
            "source_sha256": st["source_sha256"],
            "tid": r["tid"],
            "orbits": st["orbits"],
            "min_alt_km": st["min_alt_km"],
            "start_utc": r["start_utc"],
            "stop_utc": r["stop_utc"],
            "source_records": st["records"],
            "blank_counts_rows": st["blank_counts_rows"],
            "csn_rows": st["focus_mode_rows"].get("csn", 0),
            "osnb_rows": st["focus_mode_rows"].get("osnb", 0),
            "min": st["min"],
            "max": st["max"],
            "distinct": st["distinct"],
            "zero_fraction": st["zero_fraction"],
            "gt_65535_fraction": st["gt_65535_fraction"],
            "sample_sha256": st["sample_sha256"],
        })
        if k % 10 == 0 or k == len(rows):
            print(f"[{k}/{len(rows)}] {out.name} values={st['kept']} max={st['max']}")
    if len(excluded) > MAX_EXCLUDED_FRACTION * len(rows):
        raise RecipeError(f"{len(excluded)} of {len(rows)} files excluded by the homogeneity policy")
    with open(idir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for ir in index_rows:
            fh.write(json.dumps(ir, sort_keys=True) + "\n")
    tv = sum(ir["value_count"] for ir in index_rows)
    tb = sum(ir["sample_size_bytes"] for ir in index_rows)
    vc = sorted(ir["value_count"] for ir in index_rows)
    summary = {
        "samples": len(index_rows), "values": tv, "bytes": tb,
        "median_values": vc[len(vc) // 2] if len(vc) % 2 else (vc[len(vc) // 2 - 1] + vc[len(vc) // 2]) / 2,
        "min_values": vc[0], "max_values": vc[-1],
        "excluded_files": excluded,
        "blank_counts_rows_total": sum(s["blank_counts_rows"] for s in stats_all),
        "global_max": max(s["max"] for s in stats_all),
        "files": stats_all,
    }
    (fdir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True))
    print(f"build: samples={len(index_rows)} values={tv} bytes={tb} median={summary['median_values']} "
          f"excluded={len(excluded)} global_max={summary['global_max']}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p.add_argument("--config", required=True)
    p = sub.add_parser("check-downloads")
    p.add_argument("--inventory", required=True)
    p.add_argument("--downloads", required=True)
    p = sub.add_parser("build")
    p.add_argument("--inventory", required=True)
    p.add_argument("--data-root", required=True)
    a = ap.parse_args()
    try:
        {"plan": cmd_plan, "check-downloads": cmd_check_downloads, "build": cmd_build}[a.cmd](a)
    except RecipeError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
