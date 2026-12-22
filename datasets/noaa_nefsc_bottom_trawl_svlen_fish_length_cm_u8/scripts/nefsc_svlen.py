#!/usr/bin/env python3
"""NOAA NEFSC bottom-trawl survey SVLEN LENGTH (integer cm) -> uint8, one sample per cruise.

Subcommands
  check-zip  validate one downloaded survey zip (used by download.sh)
  build      emit one uint8 sample per in-scope survey cruise (CRUISE6) + samples.jsonl
  verify     independently re-derive every sample and check index / manifest / floors
  selftest   run build and verify derivations on synthetic in-memory zips

Values: the SVLEN LENGTH column (measured length in cm, 1-cm classes) of every
length-frequency row of the NEFSC standardized Fall and Spring bottom-trawl
surveys, in published row order (station > species > catch sex > ascending
length), one sample per cruise. EXPNUMLEN (expanded count at length) is not
emitted.

Missing-value / lattice policy (identical in build and verify):
  * species measured on a sub-centimetre lattice (share of non-integer LENGTH
    values >= 1% over all in-scope rows of both zips, e.g. American lobster
    carapace size classes such as 7.5, 8.3, 9.1 cm) are excluded entirely and
    counted per species;
  * in the remaining species, blank, malformed, non-integer, zero and >255
    LENGTH rows are dropped and counted (never clamped or rounded);
  * fatal if all drops together exceed 8% of in-scope rows, or the
    non-species drops exceed 1%;
  * a cruise with fewer than 1,000 kept values is not emitted (listed).

Pure standard library. Run with python3 -I.
"""
import argparse
import collections
import csv
import decimal
import hashlib
import io
import json
import re
import statistics
import sys
import zipfile
from pathlib import Path

DATASET_ID = "noaa_nefsc_bottom_trawl_svlen_fish_length_cm_u8"
SERIES_ID = "svlen_length_cm_u8"
MIN_VALUES = 1000
SUBCM_SPECIES_FRAC = 0.01
MAX_DROP_FRAC = 0.08
MAX_ROW_DROP_FRAC = 0.01
U8_MAX = 255
PURPOSE_STANDARD = "10"

# season, zip file name, member prefix, expected in-scope cruises, first, last
SURVEYS = [
    ("FALL", "22560_NEFSCFallFisheriesIndependentBottomTrawlData.zip", "22560", 62, "196307", "202504"),
    ("SPRING", "22561_NEFSCSpringFisheriesIndependentBottomTrawlData.zip", "22561", 59, "196803", "202602"),
]
SVLEN_HEADER = ["CRUISE6", "CRUISE", "STRATUM", "TOW", "STATION", "STATUS_CODE", "ID", "SVSPP",
                "CATCHSEX", "LENGTH", "EXPNUMLEN", "SCIENTIFIC_NAME", "LENGTH_COMMENT"]
CRUISES_HEADER = ["CRUISE6", "PURPOSE_CODE", "PURPOSE", "STATUS_CODE", "STATUS", "SEASON", "YEAR"]
SUPPORT_ZIP = "SVDBS_SupportTables.zip"


def die(msg):
    sys.stderr.write(f"FATAL: {msg}\n")
    sys.exit(1)


def members(prefix):
    return {
        "svbio": f"{prefix}_UNION_FSCS_SVBIO.csv",
        "svcat": f"{prefix}_UNION_FSCS_SVCAT.csv",
        "svlen": f"{prefix}_UNION_FSCS_SVLEN.csv",
        "svsta": f"{prefix}_UNION_FSCS_SVSTA.csv",
        "cruises": f"{prefix}_SVDBS_CRUISES.csv",
    }


def era_of(year):
    return "pre2009_albatross_iv_delaware_ii_yankee36" if year < 2009 else "2009plus_henry_b_bigelow_4seam3bridle"


def sample_name(season, cruise6):
    return f"{season}_{cruise6}.u8.bin"


# ============================================================ build-side parsing
def b_reader(z, name):
    return csv.reader(io.TextIOWrapper(z.open(name), encoding="latin-1", newline=""))


def b_cruises(z, prefix):
    rd = b_reader(z, members(prefix)["cruises"])
    hdr = next(rd)
    if hdr != CRUISES_HEADER:
        raise ValueError(f"cruises header {hdr}")
    out = {}
    for row in rd:
        if not row or all(not c.strip() for c in row):
            continue
        if len(row) != len(CRUISES_HEADER):
            raise ValueError(f"cruises row {row}")
        c6 = row[0].strip()
        if c6 in out:
            raise ValueError(f"duplicate cruise {c6}")
        out[c6] = {"purpose": row[1].strip(), "season": row[5].strip(), "year": int(row[6]),
                   "status": row[4].strip()}
    return out


def b_scope(cruises, season):
    return {c: v for c, v in cruises.items() if v["purpose"] == PURPOSE_STANDARD and v["season"] == season}


INT_RE = re.compile(r"[0-9]+")
DEC_RE = re.compile(r"([0-9]*)\.([0-9]+)")


def b_classify(cell):
    """('blank'|'int'|'frac'|'malformed', int value or None, float or None)."""
    s = cell.strip()
    if not s:
        return "blank", None, None
    if INT_RE.fullmatch(s):
        return "int", int(s), float(s)
    m = DEC_RE.fullmatch(s)
    if m:
        if set(m.group(2)) == {"0"}:
            return "int", int(m.group(1) or "0"), float(s)
        return "frac", None, float(s)
    return "malformed", None, None


def b_vessels(z, prefix):
    rd = b_reader(z, members(prefix)["svsta"])
    hdr = next(rd)
    ic, iv = hdr.index("CRUISE6"), hdr.index("SVVESSEL")
    ves = collections.defaultdict(collections.Counter)
    for row in rd:
        if not row:
            continue
        ves[row[ic].strip()][row[iv].strip()] += 1
    return ves


def derive_build(zips, min_values=MIN_VALUES, max_drop_frac=MAX_DROP_FRAC,
                 max_row_drop_frac=MAX_ROW_DROP_FRAC, log=print):
    """zips: list of (season, zip source, prefix). Returns (samples, stats).

    samples: ordered list of (name, bytes, meta)."""
    opened = [(season, zipfile.ZipFile(src), prefix) for season, src, prefix in zips]
    scope = {}
    cruise_info = {}
    for season, z, prefix in opened:
        cr = b_cruises(z, prefix)
        sc = b_scope(cr, season)
        for c6 in sc:
            if c6 in scope:
                raise ValueError(f"cruise {c6} in scope of two zips")
        for c6 in cr:
            if c6 in cruise_info:
                raise ValueError(f"cruise {c6} listed in two zips")
        scope.update({c: season for c in sc})
        cruise_info.update(cr)

    # ---- pass 1: per-species lattice statistics over all in-scope rows
    sp_rows = collections.Counter()
    sp_frac = collections.Counter()
    sp_name = {}
    for season, z, prefix in opened:
        rd = b_reader(z, members(prefix)["svlen"])
        hdr = next(rd)
        if hdr != SVLEN_HEADER:
            raise ValueError(f"SVLEN header {hdr}")
        for row in rd:
            if not row:
                continue
            if len(row) != 13:
                raise ValueError(f"SVLEN row with {len(row)} fields: {row[:8]}")
            c6 = row[0].strip()
            if c6 not in cruise_info:
                raise ValueError(f"SVLEN cruise {c6} not in SVDBS_CRUISES")
            if scope.get(c6) != season:
                continue
            kind, _, _ = b_classify(row[9])
            if kind == "blank":
                continue
            sp = row[7].strip()
            sp_rows[sp] += 1
            sp_name.setdefault(sp, row[11].strip())
            if kind == "frac":
                sp_frac[sp] += 1
    excluded = sorted(sp for sp in sp_frac if sp_frac[sp] / sp_rows[sp] >= SUBCM_SPECIES_FRAC)

    # ---- pass 2: emit
    acc = {}
    g = collections.Counter()
    excl_rows = collections.Counter()
    for season, z, prefix in opened:
        ves = b_vessels(z, prefix)
        rd = b_reader(z, members(prefix)["svlen"])
        next(rd)
        cur = None
        keys_full = set()
        keys_part = set()
        for row in rd:
            if not row:
                continue
            c6 = row[0].strip()
            if scope.get(c6) != season:
                g["out_of_scope_rows"] += 1
                continue
            g["in_scope_rows"] += 1
            st = acc.get(c6)
            if st is None:
                st = acc[c6] = {"vals": bytearray(), "drops": collections.Counter(), "rows": 0,
                                "max_raw": None, "blocks": 0, "dup_key_rows": 0,
                                "sex_split_same_length_rows": 0, "season": season,
                                "vessels": dict(sorted(ves.get(c6, {}).items())),
                                "prefix": prefix}
            if c6 != cur:
                cur = c6
                st["blocks"] += 1
                keys_full = set()
                keys_part = set()
            st["rows"] += 1
            sp = row[7].strip()
            kind, v, raw = b_classify(row[9])
            if raw is not None and (st["max_raw"] is None or raw > st["max_raw"]):
                st["max_raw"] = raw
            if sp in excluded:
                reason = "subcm_species"
                excl_rows[sp] += 1
            elif kind != "int":
                reason = {"blank": "blank", "frac": "nonint", "malformed": "malformed"}[kind]
            elif v == 0:
                reason = "zero"
            elif v > U8_MAX:
                reason = "over255"
            else:
                reason = None
            if reason:
                st["drops"][reason] += 1
                g["drop_" + reason] += 1
                continue
            st["vals"].append(v)
            kf = (row[6].strip(), sp, row[8].strip(), v)
            kp = (row[6].strip(), sp, v)
            if kf in keys_full:
                st["dup_key_rows"] += 1
            elif kp in keys_part:
                st["sex_split_same_length_rows"] += 1
            keys_full.add(kf)
            keys_part.add(kp)

    n_in = g["in_scope_rows"]
    n_drop = sum(v for k, v in g.items() if k.startswith("drop_"))
    n_row_drop = n_drop - g["drop_subcm_species"]
    if n_in == 0:
        raise ValueError("no in-scope SVLEN rows")
    if n_drop > max_drop_frac * n_in:
        raise ValueError(f"dropped {n_drop} of {n_in} in-scope rows (> {max_drop_frac:.0%}): {dict(g)}")
    if n_row_drop > max_row_drop_frac * n_in:
        raise ValueError(f"row-level drops {n_row_drop} of {n_in} (> {max_row_drop_frac:.0%}): {dict(g)}")

    order = sorted(acc, key=lambda c: ([s[0] for s in SURVEYS].index(acc[c]["season"]), c))
    samples = []
    small = []
    for c6 in order:
        st = acc[c6]
        info = cruise_info[c6]
        if len(st["vals"]) < min_values:
            small.append({"cruise6": c6, "season": st["season"], "values": len(st["vals"]),
                          "svlen_rows": st["rows"]})
            continue
        b = bytes(st["vals"])
        meta = {
            "cruise6": c6, "season": st["season"], "year": info["year"],
            "era": era_of(info["year"]), "vessels": st["vessels"],
            "cruise_status": info["status"], "purpose_code": info["purpose"],
            "source_member": members(st["prefix"])["svlen"],
            "svlen_rows_in_cruise": st["rows"], "dropped": dict(sorted(st["drops"].items())),
            "max_length_raw": st["max_raw"], "cruise_blocks": st["blocks"],
            "dup_key_rows": st["dup_key_rows"],
            "sex_split_same_length_rows": st["sex_split_same_length_rows"],
            "min": min(b), "max": max(b), "distinct_values": len(set(b)),
            "sha256": hashlib.sha256(b).hexdigest(),
        }
        samples.append((sample_name(st["season"], c6), b, meta))
    no_rows = sorted(c for c in scope if c not in acc)
    stats = {
        "global": dict(sorted(g.items())),
        "in_scope_cruises": len(scope),
        "in_scope_cruises_without_svlen_rows": no_rows,
        "cruises_below_min_values": small,
        "excluded_subcm_species": [
            {"svspp": sp, "name": sp_name.get(sp, ""), "nonblank_rows": sp_rows[sp],
             "nonint_rows": sp_frac[sp], "rows_dropped": excl_rows[sp]} for sp in excluded],
        "nonint_species_kept_with_rows_dropped": [
            {"svspp": sp, "name": sp_name.get(sp, ""), "nonblank_rows": sp_rows[sp], "nonint_rows": sp_frac[sp]}
            for sp in sorted(sp_frac) if sp not in excluded],
        "species_kept": len([sp for sp in sp_rows if sp not in excluded]),
        "drop_fraction": n_drop / n_in,
        "emitted_samples": len(samples),
        "emitted_values": sum(len(s[1]) for s in samples),
        "noncontiguous_cruises": sorted(c for c in acc if acc[c]["blocks"] > 1),
    }
    for _, z, _ in opened:
        z.close()
    return samples, stats


# ============================================================ verify-side parsing (independent)
def v_rows(z, name):
    """Yield dict rows (csv.DictReader) from a zip member."""
    with z.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, encoding="latin-1", newline=""))


def v_length(cell):
    """Decimal-based parse: (is_blank, Decimal or None)."""
    t = cell.strip()
    if t == "":
        return True, None
    try:
        d = decimal.Decimal(t)
    except decimal.InvalidOperation:
        return False, None
    if not d.is_finite() or d < 0:
        return False, None
    return False, d


def derive_verify(zips, min_values=MIN_VALUES):
    """Independent re-derivation. Returns ordered dict name -> (bytes, cruise6, season, year, vessels)."""
    zs = [(season, zipfile.ZipFile(src), prefix) for season, src, prefix in zips]
    owner = {}
    years = {}
    for season, z, prefix in zs:
        for r in v_rows(z, f"{prefix}_SVDBS_CRUISES.csv"):
            if not (r.get("CRUISE6") or "").strip():
                continue
            if r["PURPOSE_CODE"].strip() == "10" and r["SEASON"].strip() == season:
                c = r["CRUISE6"].strip()
                assert c not in owner, f"cruise {c} owned twice"
                owner[c] = season
                years[c] = int(r["YEAR"])
    tot = collections.Counter()
    nonint = collections.Counter()
    for season, z, prefix in zs:
        for r in v_rows(z, f"{prefix}_UNION_FSCS_SVLEN.csv"):
            if owner.get(r["CRUISE6"].strip()) != season:
                continue
            blank, d = v_length(r["LENGTH"])
            if blank:
                continue
            sp = r["SVSPP"].strip()
            tot[sp] += 1
            if d is None or d != d.to_integral_value():
                if d is not None:
                    nonint[sp] += 1
    bad_species = {sp for sp, n in nonint.items() if n * 100 >= tot[sp] * (SUBCM_SPECIES_FRAC * 100)}
    vals = collections.defaultdict(list)
    seen_rows = collections.Counter()
    dropped = 0
    for season, z, prefix in zs:
        for r in v_rows(z, f"{prefix}_UNION_FSCS_SVLEN.csv"):
            c = r["CRUISE6"].strip()
            if owner.get(c) != season:
                continue
            seen_rows[c] += 1
            if r["SVSPP"].strip() in bad_species:
                dropped += 1
                continue
            blank, d = v_length(r["LENGTH"])
            if blank or d is None or d != d.to_integral_value() or not (1 <= int(d) <= 255):
                dropped += 1
                continue
            vals[c].append(int(d))
    ves = {}
    for season, z, prefix in zs:
        for r in v_rows(z, f"{prefix}_UNION_FSCS_SVSTA.csv"):
            c = r["CRUISE6"].strip()
            ves.setdefault(c, collections.Counter())[r["SVVESSEL"].strip()] += 1
    for _, z, _ in zs:
        z.close()
    out = {}
    for season in [s[0] for s in SURVEYS]:
        for c in sorted(k for k in vals if owner[k] == season):
            if len(vals[c]) >= min_values:
                out[sample_name(season, c)] = (bytes(vals[c]), c, season, years[c],
                                               dict(sorted(ves.get(c, {}).items())))
    return out, {"bad_species": sorted(bad_species), "dropped": dropped,
                 "rows": sum(seen_rows.values())}


# ============================================================ commands
def cmd_check_zip(a):
    p = Path(a.zip)
    if p.read_bytes()[:4] != b"PK\x03\x04":
        die(f"{p.name}: not a zip")
    try:
        z = zipfile.ZipFile(p)
    except zipfile.BadZipFile as e:
        die(f"{p.name}: bad zip: {e}")
    if a.season == "SUPPORT":
        names = set(z.namelist())
        need = {"SVDBS_SVVESSEL.csv", "SVDBS_SVSPECIES_LIST.csv", "SVDBS_SEX_CODES.csv"}
        if not need <= names:
            die(f"{p.name}: support zip lacks {sorted(need - names)}")
        bad = z.testzip()
        if bad:
            die(f"{p.name}: CRC failure in {bad}")
        print(f"{p.name}\tsupport\tmembers={len(names)}")
        return
    spec = [s for s in SURVEYS if s[0] == a.season]
    if not spec:
        die(f"unknown season {a.season}")
    season, fname, prefix, n_exp, first, last = spec[0]
    if p.name != fname:
        die(f"{p.name}: expected file name {fname}")
    want = set(members(prefix).values())
    got = set(z.namelist())
    if got != want:
        die(f"{p.name}: members {sorted(got)}, expected {sorted(want)}")
    bad = z.testzip()
    if bad:
        die(f"{p.name}: CRC failure in {bad}")
    try:
        cr = b_cruises(z, prefix)
    except ValueError as e:
        die(f"{p.name}: {e}")
    sc = sorted(b_scope(cr, season))
    if len(sc) != n_exp or sc[0] != first or sc[-1] != last:
        die(f"{p.name}: in-scope cruises {len(sc)} {sc[:1]}..{sc[-1:]}, expected {n_exp} {first}..{last}")
    hdr = next(b_reader(z, members(prefix)["svlen"]))
    if hdr != SVLEN_HEADER:
        die(f"{p.name}: SVLEN header {hdr}")
    hdr = next(b_reader(z, members(prefix)["svsta"]))
    for f in ("CRUISE6", "SVVESSEL"):
        if f not in hdr:
            die(f"{p.name}: SVSTA header lacks {f}")
    print(f"{p.name}\t{season}\tcruises_total={len(cr)}\tin_scope={len(sc)}\t{sc[0]}..{sc[-1]}"
          f"\tsvlen_bytes={z.getinfo(members(prefix)['svlen']).file_size}")


def survey_zips(downloads):
    d = Path(downloads)
    out = []
    for season, fname, prefix, *_ in SURVEYS:
        p = d / fname
        if not p.is_file():
            die(f"missing {p}; run download.sh first")
        out.append((season, p, prefix))
    return out


def cmd_build(a):
    root = Path(a.data_root)
    zips = survey_zips(a.downloads)
    try:
        samples, stats = derive_build(zips)
    except ValueError as e:
        die(str(e))
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    sdir.mkdir(parents=True, exist_ok=True)
    for old in sdir.glob("*.bin"):
        old.unlink()
    idx_dir = root / "index" / DATASET_ID
    idx_dir.mkdir(parents=True, exist_ok=True)
    fdir = root / "filtered" / DATASET_ID
    fdir.mkdir(parents=True, exist_ok=True)
    rows = []
    for name, b, meta in samples:
        (sdir / name).write_bytes(b)
        row = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}",
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(b), "value_count": len(b),
        }
        row.update(meta)
        rows.append(row)
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=False) + "\n")
    counts = [r["value_count"] for r in rows]
    stats["median_values_per_sample"] = statistics.median(counts) if counts else 0
    stats["min_values_per_sample"] = min(counts) if counts else 0
    stats["max_values_per_sample"] = max(counts) if counts else 0
    allb = collections.Counter()
    for _, b, _ in samples:
        allb.update(b)
    stats["series_distinct_values"] = len(allb)
    stats["series_top_values"] = allb.most_common(5)
    stats["series_max_value"] = max(allb) if allb else None
    (fdir / "ingest_stats.json").write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print(json.dumps({k: stats[k] for k in ("global", "excluded_subcm_species",
                                             "nonint_species_kept_with_rows_dropped",
                                             "cruises_below_min_values", "in_scope_cruises_without_svlen_rows",
                                             "noncontiguous_cruises", "drop_fraction")}, indent=1))
    print(f"samples={len(rows)} values={sum(counts)} median={stats['median_values_per_sample']} "
          f"min={stats['min_values_per_sample']} max={stats['max_values_per_sample']} "
          f"distinct={stats['series_distinct_values']} maxval={stats['series_max_value']}")


def cmd_verify(a):
    import tomllib
    root = Path(a.data_root)
    zips = survey_zips(a.downloads)
    expect, vstats = derive_verify(zips)
    print(f"verify re-derivation: samples={len(expect)} excluded_species={vstats['bad_species']} "
          f"dropped_rows={vstats['dropped']} in_scope_rows={vstats['rows']}")
    if vstats["rows"] == 0 or vstats["dropped"] > MAX_DROP_FRAC * vstats["rows"]:
        die(f"drop fraction {vstats['dropped']}/{vstats['rows']} exceeds {MAX_DROP_FRAC:.0%}")
    sdir = root / "samples" / DATASET_ID / SERIES_ID
    files = sorted(p.name for p in sdir.glob("*"))
    if files != sorted(expect):
        die(f"sample files differ: extra={sorted(set(files) - set(expect))[:5]} "
            f"missing={sorted(set(expect) - set(files))[:5]}")
    idx = [json.loads(l) for l in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l]
    if len(idx) != len(expect):
        die(f"index rows {len(idx)} != expected samples {len(expect)}")
    errors = 0
    total = 0
    counts = []
    for r in idx:
        name = r["sample_path"].rsplit("/", 1)[-1]
        if name not in expect:
            die(f"index row for unexpected sample {name}")
        b, c6, season, year, vessels = expect[name]
        got = (root / r["sample_path"]).read_bytes()
        def bad(msg):
            nonlocal errors
            errors += 1
            sys.stderr.write(f"ERROR {name}: {msg}\n")
        if got != b:
            bad("bytes differ from independent re-derivation")
        if r["sample_path"] != f"samples/{DATASET_ID}/{SERIES_ID}/{name}":
            bad("sample_path")
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 8), ("endianness", "little"), ("element_size_bytes", 1),
                     ("sample_size_bytes", len(b)), ("value_count", len(b)), ("cruise6", c6),
                     ("season", season), ("year", year), ("vessels", vessels),
                     ("min", min(b)), ("max", max(b)), ("distinct_values", len(set(b))),
                     ("sha256", hashlib.sha256(b).hexdigest())):
            if r.get(k) != v:
                bad(f"index {k}={r.get(k)!r}, expected {v!r}")
        c = collections.Counter(b)
        if len(c) < 10:
            bad(f"degenerate: only {len(c)} distinct values")
        if c.most_common(1)[0][1] > 0.5 * len(b):
            bad(f"degenerate: value {c.most_common(1)[0][0]} covers >50%")
        if 0 in c:
            bad("zero length value present")
        if len(b) < MIN_VALUES:
            bad(f"only {len(b)} values")
        total += len(b)
        counts.append(len(b))
    if errors:
        die(f"{errors} verification errors")
    med = statistics.median(counts)
    if total < 10000 or med < 1000:
        die(f"below floor: total={total} median={med}")
    man = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    ser = [s for s in man.get("series", []) if s.get("id") == SERIES_ID]
    if len(ser) != 1:
        die("manifest lacks the series entry")
    s = ser[0]
    if s.get("sample_count") != len(idx) or s.get("total_size_bytes") != total:
        die(f"manifest sample_count/total_size_bytes {s.get('sample_count')}/{s.get('total_size_bytes')} "
            f"!= realized {len(idx)}/{total}")
    seasons = collections.Counter(r["season"] for r in idx)
    print(f"verify ok: samples={len(idx)} ({dict(seasons)}) values={total} median={med} "
          f"min={min(counts)} max={max(counts)}")


# ============================================================ selftest
def _mkzip(prefix, season, cruises, svlen_rows, svsta_rows):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        def q(row):
            return ",".join('"' + str(c).replace('"', '""') + '"' for c in row) + "\r\n"
        m = members(prefix)
        z.writestr(m["cruises"], q(CRUISES_HEADER) + "".join(
            q([c, p, "X", "10", "Audited", s, y]) for c, p, s, y in cruises) + "\r\n")
        z.writestr(m["svlen"], q(SVLEN_HEADER) + "".join(q(r) for r in svlen_rows))
        z.writestr(m["svsta"], q(["CRUISE6", "STATION", "SVVESSEL"]) + "".join(q(r) for r in svsta_rows))
        z.writestr(m["svbio"], "x\r\n")
        z.writestr(m["svcat"], "x\r\n")
    buf.seek(0)
    return buf


def _row(c6, stn, sp, sex, length, name="Fish, with comma (test)"):
    return [c6, c6[2:], "01260", stn, stn, "10", f"{c6}0126000{stn}", sp, sex, length, "1", name, " "]


def cmd_selftest(_a):
    fall_rows = (
        [_row("196307", "0001", "015", "0", x) for x in ["69", "70", "71", "", "300", "0", "69.0"]]
        + [_row("196307", "0001", "301", "1", x) for x in ["12.2", "7.5", "10"]]          # sub-cm species
        + [_row("196307", "0002", "073", "1", x) for x in ["30", "31"]]
        + [_row("196307", "0002", "073", "2", x) for x in ["30", "33"]]                    # sex split, same length 30
        + [_row("196399", "0001", "015", "0", "50")]                                       # out-of-scope cruise
        + [_row("196307", "0003", "073", "0", str(10 + i % 90)) for i in range(196)]
        + [_row("196307", "0003", "073", "0", "45.5")]                                     # stray non-integer, kept species
    )
    fall = _mkzip("22560", "FALL", [("196307", "10", "FALL", "1963"), ("196399", "20", "FALL", "1963")],
                  fall_rows, [["196307", "0001", "AL"], ["196307", "0002", "AL"], ["196399", "0001", "DE"]])
    spring_rows = [_row("200902", "0001", "015", "0", x) for x in ["20", "21", "255", "256"]]
    spring = _mkzip("22561", "SPRING", [("200902", "10", "SPRING", "2009")], spring_rows,
                    [["200902", "0001", "HB"]])
    zips = [("FALL", fall, "22560"), ("SPRING", spring, "22561")]
    samples, stats = derive_build(zips, min_values=1, max_drop_frac=1.0, max_row_drop_frac=1.0)
    exp_fall = bytes([69, 70, 71, 69, 30, 31, 30, 33] + [10 + i % 90 for i in range(196)])
    exp_spring = bytes([20, 21, 255])
    got = {n: b for n, b, _ in samples}
    assert got == {"FALL_196307.u8.bin": exp_fall, "SPRING_200902.u8.bin": exp_spring}, got.keys()
    assert [s["svspp"] for s in stats["excluded_subcm_species"]] == ["301"], stats
    g = stats["global"]
    assert g["drop_blank"] == 1 and g["drop_over255"] == 2 and g["drop_zero"] == 1, g
    assert g["drop_subcm_species"] == 3 and g["drop_nonint"] == 1 and g["out_of_scope_rows"] == 1, g
    meta = {n: m for n, _, m in samples}
    assert meta["FALL_196307.u8.bin"]["sex_split_same_length_rows"] == 1, meta
    assert meta["FALL_196307.u8.bin"]["dup_key_rows"] == 1 + 106  # "69.0" repeats key of "69"; 106 repeats in station 0003
    assert meta["SPRING_200902.u8.bin"]["vessels"] == {"HB": 1}
    assert meta["SPRING_200902.u8.bin"]["era"].startswith("2009plus")
    assert meta["FALL_196307.u8.bin"]["max_length_raw"] == 300.0
    for f in (fall, spring):
        f.seek(0)
    vexp, vst = derive_verify(zips, min_values=1)
    assert {n: v[0] for n, v in vexp.items()} == got, "verify derivation differs from build"
    assert vst["bad_species"] == ["301"], vst
    for f in (fall, spring):
        f.seek(0)
    samples2, _ = derive_build(zips, min_values=200, max_drop_frac=1.0, max_row_drop_frac=1.0)
    assert [n for n, _, _ in samples2] == ["FALL_196307.u8.bin"]
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("check-zip")
    p.add_argument("--zip", required=True)
    p.add_argument("--season", required=True, choices=["FALL", "SPRING", "SUPPORT"])
    p.set_defaults(fn=cmd_check_zip)
    for name, fn in (("build", cmd_build), ("verify", cmd_verify)):
        p = sub.add_parser(name)
        p.add_argument("--downloads", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
        p.set_defaults(fn=fn)
    p = sub.add_parser("selftest")
    p.set_defaults(fn=cmd_selftest)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
