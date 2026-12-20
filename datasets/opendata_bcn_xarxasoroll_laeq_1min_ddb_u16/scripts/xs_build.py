#!/usr/bin/env python3
"""Build per-installation-month uint16 LAeq,1min samples (deci-decibels) from
the locally downloaded Open Data BCN noise-network monthly ZIPs.

Pure standard library. Streams each ZIP member (no extraction to disk).
"""
import argparse
import array
import calendar
import csv
import hashlib
import io
import json
import os
import re
import sys
import zipfile

DATASET_ID = "opendata_bcn_xarxasoroll_laeq_1min_ddb_u16"
SERIES_ID = "laeq_1min_ddb_u16"
HEADER = b"Timestamp_UTC,Timestamp_local,Id_Instal,Nivell_LAeq_1min"
REGISTER_FILE = "XarxaSoroll_EquipsMonitor_Soroll.csv"
LEVEL_RE = re.compile(rb"(\d{1,3})(?:\.(\d))?")
MIN_DDB = 200    # 20.0 dB
MAX_DDB = 1300   # 130.0 dB
MIN_VALUES = 1000
STUCK_SHARE = 0.5
COLOC_OVERLAP = 0.5
MAX_INVALID_SHARE = 0.005
GAP_SECONDS = 90
SHORT_SECONDS = 30


def month_window(month):
    """UTC epoch window [start, end) for the Europe/Madrid calendar month
    (local midnight is 22:00 or 23:00 UTC on the previous day), padded so that
    the start is 2 h before 00:00 UTC on the 1st."""
    y, m = int(month[:4]), int(month[5:7])
    start = calendar.timegm((y, m, 1, 0, 0, 0)) - 7200
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    end = calendar.timegm((ny, nm, 1, 0, 0, 0))
    return start, end


def load_register(path):
    reg = {}
    if not os.path.exists(path):
        sys.exit(f"FATAL: installation register missing: {path} (needed for co-location filtering)")
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            reg[int(r["Id_Instal"])] = r
    return reg


def process_month(zip_path, member, month, stats):
    lo, hi = month_window(month)
    day_cache = {}
    groups = {}
    first_seen = []
    rows = 0
    bad = {"invalid_format": 0, "out_of_range": 0, "out_of_month": 0}
    bad_per_id = {}
    utc_local = {}
    with zipfile.ZipFile(zip_path) as z:
        with z.open(member) as raw:
            f = io.BufferedReader(raw, buffer_size=1 << 22)
            header = f.readline().rstrip(b"\r\n")
            if header != HEADER:
                sys.exit(f"FATAL {month}: header {header!r}")
            for line in f:
                line = line.rstrip(b"\r\n")
                if not line:
                    sys.exit(f"FATAL {month}: blank line after row {rows}")
                parts = line.split(b",")
                if len(parts) != 4:
                    sys.exit(f"FATAL {month}: field count {len(parts)} in {line[:120]!r}")
                rows += 1
                u, loc, iid, lev = parts
                if len(u) != 20 or u[10:11] != b"T" or u[19:20] != b"Z":
                    sys.exit(f"FATAL {month}: malformed timestamps {line[:120]!r}")
                if len(loc) == 25:
                    utc_form = False
                elif loc == u:
                    # some (newer) terminals publish Timestamp_local in UTC 'Z'
                    # form, identical to Timestamp_UTC (same instant)
                    utc_form = True
                else:
                    sys.exit(f"FATAL {month}: malformed timestamps {line[:120]!r}")
                dk = u[:10]
                base = day_cache.get(dk)
                if base is None:
                    base = calendar.timegm((int(dk[:4]), int(dk[5:7]), int(dk[8:10]), 0, 0, 0))
                    day_cache[dk] = base
                t = base + int(u[11:13]) * 3600 + int(u[14:16]) * 60 + int(u[17:19])
                i = int(iid)
                if i <= 0:
                    sys.exit(f"FATAL {month}: bad Id_Instal {iid!r}")
                g = groups.get(i)
                if g is None:
                    g = (array.array("q"), array.array("H"))
                    groups[i] = g
                    first_seen.append(i)
                if utc_form:
                    utc_local[i] = utc_local.get(i, 0) + 1
                mt = LEVEL_RE.fullmatch(lev)
                if mt is None:
                    bad["invalid_format"] += 1
                    bad_per_id[i] = bad_per_id.get(i, 0) + 1
                    continue
                v = int(mt.group(1)) * 10 + (int(mt.group(2)) if mt.group(2) is not None else 0)
                if v < MIN_DDB or v > MAX_DDB:
                    bad["out_of_range"] += 1
                    bad_per_id[i] = bad_per_id.get(i, 0) + 1
                    continue
                if t < lo or t >= hi:
                    bad["out_of_month"] += 1
                    bad_per_id[i] = bad_per_id.get(i, 0) + 1
                    continue
                g[0].append(t)
                g[1].append(v)
    # contiguity of installation blocks in the published file (informational)
    stats["rows"] = rows
    stats["invalid"] = bad
    stats["installations_seen"] = len(groups)
    stats["local_ts_utc_form_rows"] = sum(utc_local.values())
    return groups, bad_per_id, utc_local


def clean_series(ts, vals):
    """Stable sort by timestamp (only if needed), keep the first published row
    for each distinct Timestamp_UTC. Returns (ts_list, vals_array, info)."""
    n = len(ts)
    out_of_order = sum(1 for k in range(1, n) if ts[k] < ts[k - 1])
    if out_of_order:
        order = sorted(range(n), key=ts.__getitem__)
        ts = array.array("q", (ts[k] for k in order))
        vals = array.array("H", (vals[k] for k in order))
    ots = array.array("q")
    ovals = array.array("H")
    dup_same = dup_conf = 0
    prev_t = None
    for k in range(n):
        t = ts[k]
        if t == prev_t:
            if vals[k] == ovals[-1]:
                dup_same += 1
            else:
                dup_conf += 1
            continue
        ots.append(t)
        ovals.append(vals[k])
        prev_t = t
    gaps = short = missing = 0
    max_gap = 0
    for k in range(1, len(ots)):
        dt = ots[k] - ots[k - 1]
        if dt > GAP_SECONDS:
            gaps += 1
            missing += max(0, round(dt / 60) - 1)
            max_gap = max(max_gap, dt)
        elif dt < SHORT_SECONDS:
            short += 1
    info = {
        "out_of_order_rows": out_of_order,
        "dup_timestamps_same_value": dup_same,
        "dup_timestamps_conflicting_value": dup_conf,
        "gaps_over_90s": gaps,
        "missing_minutes_est": missing,
        "max_gap_seconds": max_gap,
        "intervals_under_30s": short,
    }
    return ots, ovals, info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--data-root", required=True)
    args = ap.parse_args()
    if sys.byteorder != "little":
        sys.exit("FATAL: this builder writes native arrays and requires a little-endian host")

    data_root = args.data_root
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    flt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)

    register = load_register(os.path.join(dl, REGISTER_FILE))
    with open(args.sources, encoding="utf-8") as f:
        sources = [r for r in csv.DictReader(f, delimiter="\t")]
    if [s["month"] for s in sources] != [f"2025_{m:02d}" for m in range(1, 13)]:
        sys.exit("FATAL: sources.tsv must list 2025_01..2025_12")

    index_rows = []
    all_stats = {"months": {}, "totals": {}}
    tot = {k: 0 for k in ("rows", "installations_seen", "retained", "dropped_short",
                          "dropped_constant", "dropped_stuck", "dropped_colocated", "dropped_identical",
                          "invalid_format", "out_of_range", "out_of_month",
                          "dup_timestamps_same_value", "dup_timestamps_conflicting_value",
                          "values_emitted", "bytes_emitted")}
    unregistered = set()
    for s in sources:
        month = s["month"]
        st = {}
        groups, bad_per_id, utc_local = process_month(os.path.join(dl, s["filename"]), s["member"], month, st)
        invalid_total = sum(st["invalid"].values())
        if invalid_total > MAX_INVALID_SHARE * st["rows"]:
            sys.exit(f"FATAL {month}: {invalid_total} invalid rows of {st['rows']} exceeds {MAX_INVALID_SHARE:.1%}")
        drops = {"short": [], "constant": [], "stuck": [], "colocated": [], "identical": []}
        seen_sha = {}
        dup_same_m = dup_conf_m = 0
        emitted = 0
        cands = []
        for iid in sorted(groups):
            ts, vals = groups[iid]
            ots, ovals, info = clean_series(ts, vals)
            dup_same_m += info["dup_timestamps_same_value"]
            dup_conf_m += info["dup_timestamps_conflicting_value"]
            n = len(ovals)
            if n < MIN_VALUES:
                drops["short"].append([iid, n])
                continue
            counts = {}
            for v in ovals:
                counts[v] = counts.get(v, 0) + 1
            if len(counts) < 2:
                drops["constant"].append([iid, n])
                continue
            top = max(counts.values())
            if top >= STUCK_SHARE * n:
                drops["stuck"].append([iid, n, round(top / n, 4)])
                continue
            cands.append((iid, ts, ots, ovals, info, counts, top, n))
        # Co-located parallel terminals: installations registered at the same
        # coordinates whose month time spans overlap by >= 50% of the shorter
        # span measure the same sound field simultaneously (near-copies).
        # Keep the one with the most values (tie: lower Id_Instal); sequential
        # replacements at the same point (little overlap) are all kept.
        kept_ids = set()
        kept_spans = {}
        for c in sorted(cands, key=lambda c: (-c[7], c[0])):
            iid, ots = c[0], c[2]
            reg = register.get(iid)
            key = (reg["Latitud"], reg["Longitud"]) if reg else None
            a0, a1 = ots[0], ots[-1]
            hit = None
            if key is not None:
                for kid, (b0, b1) in kept_spans.get(key, []):
                    ov = min(a1, b1) - max(a0, b0)
                    if ov >= COLOC_OVERLAP * max(1, a1 - a0):
                        hit = [iid, kid, round(ov / max(1, a1 - a0), 4)]
                        break
            if hit:
                drops["colocated"].append(hit)
                continue
            kept_ids.add(iid)
            if key is not None:
                kept_spans.setdefault(key, []).append((iid, (a0, a1)))
        drops["colocated"].sort()
        for iid, ts, ots, ovals, info, counts, top, n in cands:
            if iid not in kept_ids:
                continue
            payload = ovals.tobytes()
            sha = hashlib.sha256(payload).hexdigest()
            if sha in seen_sha:
                drops["identical"].append([iid, seen_sha[sha]])
                continue
            seen_sha[sha] = iid
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{month}_instal_{iid:05d}.bin")
            with open(os.path.join(data_root, rel), "wb") as fo:
                fo.write(payload)
            reg = register.get(iid)
            if reg is None:
                unregistered.add(iid)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "uint",
                "bit_width": 16,
                "endianness": "little",
                "element_size_bytes": 2,
                "sample_size_bytes": len(payload),
                "value_count": n,
                "unit": "0.1 dB(A)",
                "month": month,
                "id_instal": iid,
                "first_utc": ots[0],
                "last_utc": ots[-1],
                "rows_in_source": len(ts) + bad_per_id.get(iid, 0),
                "rows_dropped_invalid": bad_per_id.get(iid, 0),
                "local_ts_utc_form_rows": utc_local.get(iid, 0),
                **info,
                "distinct_values": len(counts),
                "top_value_share": round(top / n, 6),
                "min": min(ovals),
                "max": max(ovals),
                "sha256": sha,
                "register_font": reg["Font"] if reg else None,
                "register_street": f"{reg['Tipus_Via']} {reg['Nom_Carrer']} {reg['Num_Carrer']}" if reg else None,
                "register_district": reg["Nom_Districte"] if reg else None,
                "register_installed": reg["Data_Instalacio"] if reg else None,
                "register_uninstalled": (reg["Data_DesInstalacio"] or None) if reg else None,
            }
            index_rows.append(row)
            emitted += n
        retained = len(seen_sha)
        ms = {
            "rows": st["rows"],
            "installations_seen": st["installations_seen"],
            "retained": retained,
            "invalid": st["invalid"],
            "local_ts_utc_form_rows": st["local_ts_utc_form_rows"],
            "dup_timestamps_same_value": dup_same_m,
            "dup_timestamps_conflicting_value": dup_conf_m,
            "dropped_short": drops["short"],
            "dropped_constant": drops["constant"],
            "dropped_stuck": drops["stuck"],
            "dropped_colocated": drops["colocated"],
            "dropped_identical": drops["identical"],
            "values_emitted": emitted,
        }
        all_stats["months"][month] = ms
        tot["rows"] += st["rows"]
        tot["installations_seen"] += st["installations_seen"]
        tot["retained"] += retained
        for k in ("short", "constant", "stuck", "colocated", "identical"):
            tot["dropped_" + k] += len(drops[k])
        for k, v in st["invalid"].items():
            tot[k] += v
        tot["dup_timestamps_same_value"] += dup_same_m
        tot["dup_timestamps_conflicting_value"] += dup_conf_m
        tot["values_emitted"] += emitted
        tot["bytes_emitted"] += 2 * emitted
        print(f"{month}: rows={st['rows']} installations={st['installations_seen']} retained={retained} "
              f"short={len(drops['short'])} constant={len(drops['constant'])} stuck={len(drops['stuck'])} "
              f"colocated={len(drops['colocated'])} identical={len(drops['identical'])} invalid={st['invalid']} dup_same={dup_same_m} "
              f"dup_conflict={dup_conf_m} values={emitted}", flush=True)

    tot["distinct_installations_retained"] = len({r["id_instal"] for r in index_rows})
    tot["unregistered_installations"] = sorted(unregistered)
    tot["register_entries"] = len(register)
    all_stats["totals"] = tot
    with open(os.path.join(idx_dir, "samples.jsonl"), "w", encoding="utf-8") as f:
        for r in index_rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    with open(os.path.join(flt_dir, "ingest_stats.json"), "w", encoding="utf-8") as f:
        json.dump(all_stats, f, indent=1, ensure_ascii=False, sort_keys=True)
    vc = sorted(r["value_count"] for r in index_rows)
    print(f"TOTAL samples={len(index_rows)} values={tot['values_emitted']} bytes={tot['bytes_emitted']} "
          f"median_values={vc[len(vc) // 2] if vc else 0} installations={tot['distinct_installations_retained']}")
    if not index_rows:
        sys.exit("FATAL: no samples emitted")


if __name__ == "__main__":
    main()
