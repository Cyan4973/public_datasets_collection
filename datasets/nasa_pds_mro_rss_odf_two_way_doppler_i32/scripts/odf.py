#!/usr/bin/env python3
"""MRO RSS DSN Orbit Data File (TRK-2-18 ODF) decoder for
nasa_pds_mro_rss_odf_two_way_doppler_i32.

Subcommands:
  check <lbl> <odf> <stem>        structural validation (used by download.sh)
  build <recipe_dir> <data_dir>   emit samples + index (used by build.sh)

ODF layout (PDS3 label + TRK-2-18 1996 spec, 36-byte big-endian records,
1-based record numbers in label pointers):
  ^ODF3A_TABLE  Orbit Data Group header (primary key 109)
  ^ODF3C_TABLE  first Orbit Data Group data record; the group runs up to the
                record before the next label pointer (ODF4A<dss> ramp header,
                primary key 2030; ODF5A clock offsets, 3030; or ODF8A EOF, -1).
                Several 4A/4B pairs (one per station) may follow; some files
                have none, so the end is min(pointer > ^ODF3C), never a fixed
                record number.
Orbit data record words (struct '>IIiiIIIQ'):
  w1 Item 1  time tag integer seconds since 1950-01-01 0h UTC
  w2 Item 2  time tag fractional ms (bits 31..22), Item 3 downlink delay
  w3 Item 4  observable integer part (MSB_INTEGER)            -> series 1
  w4 Item 5  observable fractional part x 1e9 (MSB_INTEGER)   -> series 2
  w5 Items 6-14: format(3) rcv_dss(7) tx_dss(7) network(2) data_type(6)
                 dl_band(2) ul_band(2) exc_band(2) validity(1, 0 = good)
  w6 Item 15 (7 bits) = Doppler channel number, Item 16 spacecraft id, ...
  q  Items 20-22: Item 21 (bits 21..42) = compression (count) time in 0.01 s
"""
import hashlib
import json
import os
import re
import shutil
import struct
import sys

DATASET_ID = "nasa_pds_mro_rss_odf_two_way_doppler_i32"
RECORD = 36
REC = struct.Struct(">IIiiIIIQ")
INT32_MIN = -2147483648
MIN_TRACK = 1000
SERIES_INT = "odf_dt12_observable_integer_hz_i32"
SERIES_FRAC = "odf_dt12_observable_fraction_1e9hz_i32"
NEXT_GROUP_KEYS = (2030, 3030, -1)  # ramp header, clock-offset header, EOF


def parse_label(path, stem):
    text = open(path, encoding="latin-1").read()
    rb = re.search(r"^\s*RECORD_BYTES\s*=\s*(\d+)", text, re.M)
    fr = re.search(r"^\s*FILE_RECORDS\s*=\s*(\d+)", text, re.M)
    if not rb or int(rb.group(1)) != RECORD or not fr:
        raise ValueError(f"{path}: RECORD_BYTES/FILE_RECORDS missing or not 36")
    if "MRO-M-RSS-1-MAGR-V1.0" not in text:
        raise ValueError(f"{path}: DATA_SET_ID MRO-M-RSS-1-MAGR-V1.0 not found")
    pid = re.search(r'^\s*PRODUCT_ID\s*=\s*"([^"]+)"', text, re.M)
    if not pid or pid.group(1).lower() != stem.lower() + ".odf":
        raise ValueError(f"{path}: PRODUCT_ID does not match {stem}")
    ptrs = {}
    for name, fname, rec in re.findall(r'^\s*\^(\w+)\s*=\s*\(\s*"([^"]+)"\s*,\s*(\d+)\s*\)', text, re.M):
        if fname.lower() != stem.lower() + ".odf":
            raise ValueError(f"{path}: pointer {name} names {fname}")
        ptrs[name.upper()] = int(rec)
    if "ODF3C_TABLE" not in ptrs:
        raise ValueError(f"{path}: no ^ODF3C_TABLE pointer")
    m = re.search(r"OBJECT\s*=\s*ODF3C_TABLE\s.*?\bROWS\s*=\s*(\d+)", text, re.S)
    if not m:
        raise ValueError(f"{path}: ODF3C_TABLE ROWS missing")
    start = ptrs["ODF3C_TABLE"]
    later = [v for v in ptrs.values() if v > start]
    if not later:
        raise ValueError(f"{path}: no pointer after ^ODF3C_TABLE")
    end = min(later)
    rows = int(m.group(1))
    if rows != end - start:
        raise ValueError(f"{path}: ODF3C ROWS {rows} != {end} - {start}")
    return {"file_records": int(fr.group(1)), "start": start, "end": end, "rows": rows,
            "pointers": ptrs}


def check_structure(lab, data, path):
    if len(data) != lab["file_records"] * RECORD:
        raise ValueError(f"{path}: size {len(data)} != FILE_RECORDS*36 {lab['file_records'] * RECORD}")
    s, e = lab["start"], lab["end"]
    hdr = struct.unpack_from(">i", data, (s - 2) * RECORD)[0]
    if hdr != 109:
        raise ValueError(f"{path}: record {s - 1} primary key {hdr} != 109 (orbit data header)")
    nxt = struct.unpack_from(">i", data, (e - 1) * RECORD)[0]
    if nxt not in NEXT_GROUP_KEYS:
        raise ValueError(f"{path}: record {e} primary key {nxt} not a group header {NEXT_GROUP_KEYS}")
    return data[(s - 1) * RECORD:(e - 1) * RECORD]


def decode_tracks(lab, data, path):
    """Return (tracks, stats). tracks: list of dicts sorted by (dss, channel)."""
    orbit = check_structure(lab, data, path)
    st = {"orbit_records": len(orbit) // RECORD}
    drop = {}

    def bump(k, n=1):
        drop[k] = drop.get(k, 0) + n

    groups = {}
    for t1, w2, i4, i5, w5, w6, _w7, q in REC.iter_unpack(orbit):
        if w5 >> 29 != 2:
            raise ValueError(f"{path}: format id {w5 >> 29} != 2")
        dt = (w5 >> 7) & 63
        if dt != 12:
            bump(f"data_type_{dt}")
            continue
        if (w5 >> 5) & 3 != 2:
            bump("downlink_band_not_x")
            continue
        if (w5 >> 3) & 3 != 2:
            bump("uplink_band_not_x")
            continue
        if (w5 >> 1) & 3 != 2:
            bump("exciter_band_not_x")
            continue
        if w5 & 1:
            bump("validity_bad")
            continue
        if (q >> 22) & 0x3FFFFF != 100:
            bump("count_time_not_1s")
            continue
        rs = (w5 >> 22) & 127
        if (w5 >> 15) & 127 != rs:
            bump("tx_station_ne_rx_station")
            continue
        if i4 == INT32_MIN:
            bump("sentinel_int32_min")
            continue
        if not -1_000_000_000 < i5 < 1_000_000_000:
            bump("fraction_out_of_range")
            continue
        tag = t1 * 1000 + (w2 >> 22)
        groups.setdefault((rs, w6 >> 25), []).append((tag, i4, i5))
    for key, g in groups.items():
        for a, b in zip(g, g[1:]):
            if b[0] <= a[0]:
                raise ValueError(f"{path}: time tags not increasing in dss {key[0]} channel {key[1]}")
    st["kept_after_record_filters"] = sum(len(g) for g in groups.values())
    # Parallel receiver channels of one station duplicate the same epochs.
    # Larger tracks first (tie: lower dss, lower channel); records whose time
    # tag already belongs to an emitted track of the same station are dropped.
    seen = {}
    tracks = []
    for key in sorted(groups, key=lambda k: (-len(groups[k]), k)):
        taken = seen.setdefault(key[0], set())
        g = [r for r in groups[key] if r[0] not in taken]
        if len(g) < len(groups[key]):
            bump("parallel_channel_duplicate", len(groups[key]) - len(g))
        if len(g) < MIN_TRACK:
            bump("short_track_lt_1000", len(g))
            continue
        taken.update(r[0] for r in g)
        tracks.append({"dss": key[0], "channel": key[1], "records": g})
    tracks.sort(key=lambda t: (t["dss"], t["channel"]))
    st["emitted_values"] = sum(len(t["records"]) for t in tracks)
    st["emitted_tracks"] = len(tracks)
    st["dropped"] = dict(sorted(drop.items()))
    return tracks, st


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv")) as f:
        header = f.readline().rstrip("\n").split("\t")
        for line in f:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def cmd_check(lbl, odf, stem):
    lab = parse_label(lbl, stem)
    data = open(odf, "rb").read()
    tracks, st = decode_tracks(lab, data, odf)
    print(f"check_ok stem={stem} orbit_records={st['orbit_records']} "
          f"emitted_values={st['emitted_values']} tracks={st['emitted_tracks']}")


def cmd_build(recipe_dir, data_dir):
    dl = os.path.join(data_dir, "downloads", DATASET_ID, "odf")
    inv = os.path.join(data_dir, "downloads", DATASET_ID, "download_inventory.tsv")
    if not os.path.isfile(inv):
        raise SystemExit("download_inventory.tsv missing; run download.sh first")
    sources = read_sources(recipe_dir)
    samp_root = os.path.join(data_dir, "samples", DATASET_ID)
    idx_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (samp_root, idx_dir):
        shutil.rmtree(d, ignore_errors=True)
    for d in (os.path.join(samp_root, SERIES_INT), os.path.join(samp_root, SERIES_FRAC), idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    index_rows = []
    per_file = []
    totals = {}
    files_without_tracks = 0
    for n, src in enumerate(sources, 1):
        stem = src["stem"]
        odf = os.path.join(dl, stem + ".odf")
        if os.path.getsize(odf) != int(src["odf_bytes"]):
            raise SystemExit(f"{odf}: size differs from sources.tsv")
        lab = parse_label(os.path.join(dl, stem + ".lbl"), stem)
        data = open(odf, "rb").read()
        tracks, st = decode_tracks(lab, data, odf)
        st["stem"] = stem
        per_file.append(st)
        for k in ("orbit_records", "kept_after_record_filters", "emitted_values", "emitted_tracks"):
            totals[k] = totals.get(k, 0) + st[k]
        for k, v in st["dropped"].items():
            totals.setdefault("dropped", {})
            totals["dropped"][k] = totals["dropped"].get(k, 0) + v
        if not tracks:
            files_without_tracks += 1
        for t in tracks:
            recs = t["records"]
            name = f"{stem}_dss{t['dss']:02d}_ch{t['channel']:02d}.i32"
            tags = [r[0] for r in recs]
            steps = [b - a for a, b in zip(tags, tags[1:])]
            common = {
                "source_stem": stem,
                "receiving_station": t["dss"],
                "doppler_channel": t["channel"],
                "time_tag_first_ms_since_1950": tags[0],
                "time_tag_last_ms_since_1950": tags[-1],
                "time_steps_not_1s": sum(1 for s in steps if s != 1000),
                "max_time_step_s": max(steps) / 1000.0 if steps else 0.0,
            }
            for series, col in ((SERIES_INT, 1), (SERIES_FRAC, 2)):
                vals = [r[col] for r in recs]
                blob = struct.pack(f"<{len(vals)}i", *vals)
                rel = os.path.join("samples", DATASET_ID, series, name)
                with open(os.path.join(data_dir, rel), "wb") as f:
                    f.write(blob)
                row = {
                    "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel,
                    "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                    "element_size_bytes": 4, "sample_size_bytes": len(blob),
                    "value_count": len(vals), "min": min(vals), "max": max(vals),
                    "sha256": hashlib.sha256(blob).hexdigest(),
                }
                row.update(common)
                index_rows.append(row)
        if n % 50 == 0:
            print(f"progress files={n}/{len(sources)} values={totals['emitted_values']}", flush=True)
    index_rows.sort(key=lambda r: (r["series_id"], r["sample_path"]))
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    totals["files"] = len(sources)
    totals["files_without_emitted_tracks"] = files_without_tracks
    with open(os.path.join(filt_dir, "ingest_stats.json"), "w") as f:
        json.dump({"totals": totals, "per_file": per_file}, f, indent=1, sort_keys=True)
    for series in (SERIES_INT, SERIES_FRAC):
        rows = [r for r in index_rows if r["series_id"] == series]
        print(f"series={series} samples={len(rows)} values={sum(r['value_count'] for r in rows)} "
              f"bytes={sum(r['sample_size_bytes'] for r in rows)}")
    print("totals", json.dumps(totals, sort_keys=True))


def main():
    if len(sys.argv) >= 2 and sys.argv[1] == "check" and len(sys.argv) == 5:
        cmd_check(*sys.argv[2:])
    elif len(sys.argv) >= 2 and sys.argv[1] == "build" and len(sys.argv) == 4:
        cmd_build(*sys.argv[2:])
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main()
