#!/usr/bin/env python3
"""Météo-France high-resolution radiosonde ascents -> per-ascent int32 pressure.

Subcommands:
  select     author-time: parse S3 ListObjects XML pages, pick stratified files,
             write sources.tsv (key, size, MD5 ETag).
  check      download-time: validate every pinned file (size, MD5, CSV header).
  build      parse local CSVs, select the main ascent block, emit p_niv as
             little-endian int32, one ascent per sample, plus samples.jsonl.
  verify     independently re-parse every pinned source with a second parser
             and check the emitted samples, index, and manifest totals.

Pure standard library.
"""
import argparse
import array
import collections
import hashlib
import json
import os
import re
import sys
import xml.etree.ElementTree as ET

DATASET_ID = "meteofrance_rs_hr_ascent_pressure_pa_i32"
SERIES_ID = "rs_hr_ascent_pressure_pa_i32"
YEARS = ("2022", "2023", "2024", "2025")
HOURS = ("00", "12")
PER_STRATUM = 4          # files per (station, year, month, hour)
# Routine high-resolution stations. Mangareva (91948) and Rapa (91958) only
# publish ~150-350-level profiles and are excluded.
STATIONS = ("07110", "07145", "07510", "07645", "07761", "61980", "61998",
            "78897", "81405", "89642", "91592", "91925", "91938")
MIN_FILE_BYTES = 120000  # a 1,000-level ascent block alone is ~80 KB of text
MIN_LEVELS = 1000        # minimum valid p_niv levels per kept ascent
MIN_SURFACE_PA = 85000   # first valid p_niv must be near station level
MAX_PA = 110000
LATTICE_PA = 10
MISSING_TOKENS = ("", "mq")
INVALID_HEIGHT = ("", "mq", "999999", "999999.000000")
KEY_RE = re.compile(
    r"^data/OBS/RS/(\d{4})/(\d{2})/(\d{2})/(\d{5})\.(\d{4})(\d{2})(\d{2})(\d{2})\.HR_complet\.csv$")
SOURCE_COLUMNS = ("key", "filename", "size_bytes", "md5", "last_modified",
                  "station", "year", "month", "day", "hour")


def die(msg):
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


# --------------------------------------------------------------------------
# select
# --------------------------------------------------------------------------
def cmd_select(args):
    ns = "{http://s3.amazonaws.com/doc/2006-03-01/}"
    objs = {}
    pages = sorted(f for f in os.listdir(args.listing_dir) if f.endswith(".xml"))
    if len(pages) < 48:
        die(f"expected >= 48 month listings, found {len(pages)}")
    for name in pages:
        root = ET.parse(os.path.join(args.listing_dir, name)).getroot()
        for c in root.iter(ns + "Contents"):
            key = c.find(ns + "Key").text
            objs[key] = (int(c.find(ns + "Size").text),
                         c.find(ns + "ETag").text.strip('"'),
                         c.find(ns + "LastModified").text)
    stats = collections.Counter()
    strata = collections.defaultdict(list)
    for key, (size, etag, lm) in objs.items():
        stats["listed"] += 1
        m = KEY_RE.match(key)
        if not m:
            stats["other_key_pattern"] += 1
            continue
        y, mo, d, sta, y2, mo2, d2, hh = m.groups()
        if (y, mo, d) != (y2, mo2, d2) or y not in YEARS:
            stats["date_mismatch_or_year"] += 1
            continue
        if hh not in HOURS:
            stats["non_synoptic_hour"] += 1
            continue
        if sta not in STATIONS:
            stats["excluded_station"] += 1
            continue
        if size < MIN_FILE_BYTES:
            stats["below_min_file_bytes"] += 1
            continue
        if not re.fullmatch(r"[0-9a-f]{32}", etag):
            stats["non_md5_etag"] += 1
            continue
        stats["eligible"] += 1
        strata[(sta, y, mo, hh)].append((d, key, size, etag, lm))
    chosen = []
    for skey in sorted(strata):
        files = sorted(strata[skey])
        n = len(files)
        if n <= PER_STRATUM:
            picks = list(range(n))
        else:
            picks = [int((k + 0.5) * n / PER_STRATUM) for k in range(PER_STRATUM)]
        sta, y, mo, hh = skey
        for i in picks:
            d, key, size, etag, lm = files[i]
            chosen.append((key, os.path.basename(key), size, etag, lm, sta, y, mo, d, hh))
    chosen.sort(key=lambda r: (r[5], r[6], r[7], r[8], r[9]))
    with open(args.out, "w") as f:
        f.write("\t".join(SOURCE_COLUMNS) + "\n")
        for r in chosen:
            f.write("\t".join(str(x) for x in r) + "\n")
    per_station = collections.Counter(r[5] for r in chosen)
    print(json.dumps({"stats": stats, "strata": len(strata), "selected": len(chosen),
                      "selected_bytes": sum(r[2] for r in chosen),
                      "per_station": per_station}, indent=1, sort_keys=True))


def read_sources(path):
    rows = []
    with open(path) as f:
        header = f.readline().rstrip("\n").split("\t")
        if tuple(header) != SOURCE_COLUMNS:
            die(f"unexpected sources.tsv header {header}")
        for line in f:
            vals = line.rstrip("\n").split("\t")
            r = dict(zip(header, vals))
            r["size_bytes"] = int(r["size_bytes"])
            rows.append(r)
    return rows


def md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# check (download validation)
# --------------------------------------------------------------------------
def cmd_check(args):
    rows = read_sources(args.sources)
    bad = []
    ok_bytes = 0
    for r in rows:
        p = os.path.join(args.download_dir, r["filename"])
        if not os.path.isfile(p):
            bad.append(r["filename"])
            continue
        if os.path.getsize(p) != r["size_bytes"] or md5_file(p) != r["md5"]:
            os.remove(p)
            bad.append(r["filename"])
            continue
        with open(p, "rb") as f:
            head = f.read(64)
        if not head.startswith(b"numer_sta,date,"):
            die(f"semantically invalid payload (not a Météo-France RS CSV): {r['filename']}")
        ok_bytes += r["size_bytes"]
    with open(args.missing_out, "w") as f:
        for name in bad:
            f.write(name + "\n")
    print(f"check files={len(rows)} ok={len(rows) - len(bad)} missing_or_bad={len(bad)} ok_bytes={ok_bytes}")


# --------------------------------------------------------------------------
# primary parser (build)
# --------------------------------------------------------------------------
def parse_blocks(text, name):
    """Return list of dicts: header fields + 'p_tokens' (first column of rows)."""
    lines = [ln for ln in text.splitlines() if ln.strip()]  # blank lines are never rows
    i, n = 0, len(lines)
    blocks = []
    while i < n:
        line = lines[i]
        if not line.startswith("numer_sta,"):
            raise ValueError(f"{name}: unexpected line {i + 1}: {line[:60]!r}")
        if i + 2 >= n:
            raise ValueError(f"{name}: truncated header at line {i + 1}")
        hdr = line.rstrip(",").split(",")
        val = lines[i + 1].rstrip(",").split(",")
        if len(hdr) != len(val):
            raise ValueError(f"{name}: header/value width mismatch at line {i + 1}")
        h = dict(zip(hdr, val))
        if not lines[i + 2].startswith("p_niv,"):
            raise ValueError(f"{name}: missing p_niv column line at {i + 3}")
        i += 3
        toks = []
        while i < n and not lines[i].startswith(("numer_sta,", "p_cis,")):
            toks.append(lines[i].split(",", 1)[0].strip())
            i += 1
        h["p_tokens"] = toks
        blocks.append(h)
        if i < n and lines[i].startswith("p_cis,"):
            i += 1
            while i < n and not lines[i].startswith("numer_sta,"):
                i += 1
    return blocks


def extract_ascent(path):
    """Return (values, info) or (None, info with 'reject')."""
    name = os.path.basename(path)
    with open(path, "r", encoding="ascii") as f:
        text = f.read()
    info = {"file": name}
    try:
        blocks = parse_blocks(text, name)
    except ValueError as e:
        info["reject"] = "malformed"
        info["detail"] = str(e)
        return None, info
    info["n_blocks"] = len(blocks)
    cands = []
    for b in blocks:
        ht = b.get("ht_sta_mer", "").strip()
        if ht in INVALID_HEIGHT:
            continue
        nb = b.get("nb_niv", "").strip()
        if not nb.isdigit() or int(nb) != len(b["p_tokens"]):
            info["reject"] = "nb_niv_mismatch"
            return None, info
        cands.append(b)
    if not cands:
        info["reject"] = "no_station_level_block"
        return None, info
    best = max(cands, key=lambda b: len(b["p_tokens"]))  # first max on ties
    info["rs_type"] = best.get("rs_type", "")
    info["launch"] = best.get("date", "")
    info["nb_niv"] = len(best["p_tokens"])
    vals = []
    missing = 0
    for t in best["p_tokens"]:
        if t in MISSING_TOKENS:
            missing += 1
            continue
        if not re.fullmatch(r"-?\d+", t):
            info["reject"] = "non_integer_p_niv"
            return None, info
        vals.append(int(t))
    info["missing_dropped"] = missing
    if len(vals) < MIN_LEVELS:
        info["reject"] = "below_min_levels"
        info["n_valid"] = len(vals)
        return None, info
    if vals[0] < MIN_SURFACE_PA:
        info["reject"] = "first_level_not_near_surface"
        info["p0"] = vals[0]
        return None, info
    off = sum(1 for v in vals if v % LATTICE_PA)
    if off:
        info["reject"] = "off_10pa_lattice"
        info["off_lattice"] = off
        return None, info
    if min(vals) <= 0 or max(vals) > MAX_PA:
        info["reject"] = "out_of_range"
        return None, info
    return vals, info


def load_manifest_series(manifest_path):
    try:
        import tomllib
    except ImportError:  # pragma: no cover
        return None
    with open(manifest_path, "rb") as f:
        m = tomllib.load(f)
    for s in m.get("series", []):
        if s.get("id") == SERIES_ID:
            return s
    return None


def cmd_build(args):
    root = os.path.join(args.repo_root, args.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID, "csv")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    rows = read_sources(args.sources)
    rejects = collections.Counter()
    reject_log = []
    per_station = collections.Counter()
    per_year = collections.Counter()
    per_hour = collections.Counter()
    rs_types = collections.Counter()
    total_values = 0
    total_missing = 0
    index_rows = []
    for r in rows:
        p = os.path.join(dl, r["filename"])
        if not os.path.isfile(p) or os.path.getsize(p) != r["size_bytes"]:
            die(f"missing or wrong-size local file {r['filename']}; run download.sh")
        vals, info = extract_ascent(p)
        if vals is None:
            rejects[info["reject"]] += 1
            reject_log.append(info)
            continue
        a = array.array("i", vals)
        if sys.byteorder != "little":
            a.byteswap()
        data = a.tobytes()
        stem = f"{r['station']}_{r['year']}{r['month']}{r['day']}{r['hour']}"
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, stem + ".bin")
        with open(os.path.join(root, rel), "wb") as f:
            f.write(data)
        total_values += len(vals)
        total_missing += info["missing_dropped"]
        per_station[r["station"]] += 1
        per_year[r["year"]] += 1
        per_hour[r["hour"]] += 1
        rs_types[info["rs_type"]] += 1
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "int", "bit_width": 32, "endianness": "little",
            "element_size_bytes": 4, "sample_size_bytes": len(data),
            "value_count": len(vals), "source_key": r["key"],
            "station": r["station"], "nominal_time": stem.split("_")[1],
            "launch_time": info["launch"], "rs_type": info["rs_type"],
            "missing_dropped": info["missing_dropped"],
            "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(data).hexdigest(),
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for row in index_rows:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in index_rows)
    stats = {
        "sources": len(rows), "samples": len(index_rows),
        "total_values": total_values, "total_bytes": 4 * total_values,
        "median_values": sizes[len(sizes) // 2] if sizes else 0,
        "min_values": sizes[0] if sizes else 0, "max_values": sizes[-1] if sizes else 0,
        "missing_rows_dropped": total_missing, "rejects": rejects,
        "per_station": per_station, "per_year": per_year, "per_hour": per_hour,
        "rs_types": rs_types,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    with open(os.path.join(filt_dir, "rejected_sources.jsonl"), "w") as f:
        for info in reject_log:
            f.write(json.dumps(info, sort_keys=True) + "\n")
    print(json.dumps(stats, indent=1, sort_keys=True))
    if not index_rows:
        die("no samples emitted")


# --------------------------------------------------------------------------
# independent verifier parser
# --------------------------------------------------------------------------
def verify_parse(raw):
    """Second, independent parser: byte-level scan using section markers.

    Returns list of (header_dict, [first-column tokens]) for p_niv sections.
    """
    sections = []
    cur = None
    mode = None
    pending_header = None
    expect_values = False
    for ln in raw.split(b"\n"):
        ln = ln.rstrip(b"\r")
        if not ln.strip():
            continue  # blank lines are never data rows (a missing p_niv starts with ',')
        if ln.startswith(b"numer_sta,"):
            pending_header = ln.decode("ascii").split(",")
            expect_values = True
            mode = None
            continue
        if expect_values:
            vals = ln.decode("ascii").split(",")
            cur = {"hdr": {k: v for k, v in zip(pending_header, vals) if k}, "p": []}
            sections.append(cur)
            expect_values = False
            continue
        if ln.startswith(b"p_niv,"):
            mode = "p"
            continue
        if ln.startswith(b"p_cis,"):
            mode = "cis"
            continue
        if mode == "p":
            cur["p"].append(ln.split(b",")[0].decode("ascii").strip())
        elif mode is None:
            raise ValueError("stray line outside sections")
    return sections


def verify_extract(path):
    with open(path, "rb") as f:
        raw = f.read()
    try:
        secs = verify_parse(raw)
    except Exception:
        return None, "malformed"
    good = []
    for s in secs:
        if s["hdr"].get("ht_sta_mer", "").strip() in INVALID_HEIGHT:
            continue
        if str(len(s["p"])) != s["hdr"].get("nb_niv", "").strip():
            return None, "nb_niv_mismatch"
        good.append(s)
    if not good:
        return None, "no_station_level_block"
    longest = len(max(good, key=lambda s: len(s["p"]))["p"])
    sec = next(s for s in good if len(s["p"]) == longest)
    vals = []
    for t in sec["p"]:
        if t == "" or t == "mq":
            continue
        try:
            v = int(t, 10)
        except ValueError:
            return None, "non_integer_p_niv"
        vals.append(v)
    if len(vals) < MIN_LEVELS:
        return None, "below_min_levels"
    if vals[0] < MIN_SURFACE_PA:
        return None, "first_level_not_near_surface"
    if any(v % LATTICE_PA for v in vals):
        return None, "off_10pa_lattice"
    if min(vals) <= 0 or max(vals) > MAX_PA:
        return None, "out_of_range"
    return vals, None


def cmd_verify(args):
    import struct
    root = os.path.join(args.repo_root, args.data_dir)
    dl = os.path.join(root, "downloads", DATASET_ID, "csv")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    rows = read_sources(args.sources)
    index = {}
    with open(idx_path) as f:
        for line in f:
            row = json.loads(line)
            if row["sample_path"] in index:
                die(f"duplicate index row {row['sample_path']}")
            index[row["sample_path"]] = row
    on_disk = {os.path.join("samples", DATASET_ID, SERIES_ID, f)
               for f in os.listdir(out_dir) if f.endswith(".bin")}
    if on_disk != set(index):
        die(f"index/sample file set mismatch: {len(on_disk)} files vs {len(index)} rows")
    expected = set()
    rejects = collections.Counter()
    hashes = set()
    total_values = 0
    total_bytes = 0
    counts = []
    stations = collections.Counter()
    for r in rows:
        p = os.path.join(dl, r["filename"])
        if os.path.getsize(p) != r["size_bytes"]:
            die(f"source size changed {r['filename']}")
        if md5_file(p) != r["md5"]:
            die(f"source MD5 changed {r['filename']}")
        vals, why = verify_extract(p)
        rel = os.path.join("samples", DATASET_ID, SERIES_ID,
                           f"{r['station']}_{r['year']}{r['month']}{r['day']}{r['hour']}.bin")
        if vals is None:
            rejects[why] += 1
            if rel in index:
                die(f"{rel} emitted but verifier rejects source ({why})")
            continue
        expected.add(rel)
        if rel not in index:
            die(f"verifier accepts {r['filename']} but no sample emitted")
        with open(os.path.join(root, rel), "rb") as f:
            data = f.read()
        if len(data) % 4:
            die(f"{rel} size not a multiple of 4")
        got = list(struct.unpack("<%di" % (len(data) // 4), data))
        if got != vals:
            die(f"{rel} content differs from independent re-derivation")
        row = index[rel]
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
            "bit_width": 32, "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(data), "value_count": len(vals),
            "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(data).hexdigest(), "station": r["station"],
            "source_key": r["key"],
        }
        for k, v in checks.items():
            if row.get(k) != v:
                die(f"{rel} index field {k}={row.get(k)!r} expected {v!r}")
        if len(set(vals)) < 100:
            die(f"{rel} degenerate: fewer than 100 distinct values")
        if max(vals) - min(vals) < 20000:
            die(f"{rel} degenerate: pressure span below 20,000 Pa")
        if row["sha256"] in hashes:
            die(f"{rel} duplicate sample content")
        hashes.add(row["sha256"])
        total_values += len(vals)
        total_bytes += len(data)
        counts.append(len(vals))
        stations[r["station"]] += 1
    if expected != set(index):
        die("emitted sample set differs from verifier-accepted sources")
    counts.sort()
    median = counts[len(counts) // 2]
    if total_values < 10000 and total_bytes < 100000:
        die("aggregate floor not met")
    if median < 1000:
        die("median sample floor not met")
    s = load_manifest_series(args.manifest)
    if s is None:
        die("manifest series not found")
    if s.get("sample_count") != len(index) or s.get("total_size_bytes") != total_bytes:
        die(f"manifest totals mismatch: manifest sample_count={s.get('sample_count')} "
            f"total_size_bytes={s.get('total_size_bytes')} realized {len(index)} / {total_bytes}")
    print(json.dumps({"verified_samples": len(index), "total_values": total_values,
                      "total_bytes": total_bytes, "median_values": median,
                      "verifier_rejects": rejects, "stations": stations},
                     indent=1, sort_keys=True))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("select")
    a.add_argument("--listing-dir", required=True)
    a.add_argument("--out", required=True)
    a = sub.add_parser("check")
    a.add_argument("--sources", required=True)
    a.add_argument("--download-dir", required=True)
    a.add_argument("--missing-out", required=True)
    for name in ("build", "verify"):
        a = sub.add_parser(name)
        a.add_argument("--repo-root", required=True)
        a.add_argument("--data-dir", required=True)
        a.add_argument("--sources", required=True)
        a.add_argument("--manifest", required=False)
    args = ap.parse_args()
    {"select": cmd_select, "check": cmd_check, "build": cmd_build,
     "verify": cmd_verify}[args.cmd](args)


if __name__ == "__main__":
    main()
