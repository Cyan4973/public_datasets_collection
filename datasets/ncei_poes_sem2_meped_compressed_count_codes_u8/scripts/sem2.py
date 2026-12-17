#!/usr/bin/env python3
"""NOAA POES/MetOp SEM-2 Level-0b archive reader (pure stdlib) for the
ncei_poes_sem2_meped_compressed_count_codes_u8 recipe.

Record layout (NCEI unpackSem2_v2.c, SEM-2 archive documentation SEM2v1.2
Appendix A): fixed 2544-byte big-endian records, 32 s each, holding 16
two-second MEPED readouts. For 8-second block g (0..3) and 2-second readout i
(0..3) inside it (readout jj = 4*g + i):

  0-deg telescope channel k (0..8):  byte MEP0_BASE[g]  + 9*i + k
  90-deg telescope channel k:        byte MEP90_BASE[g] + 9*i + k
  missing-data flag (pad inserted):  byte MDF_BASE[g] + 40*i + (k + 1)   (0-deg)
                                     byte MDF_BASE[g] + 40*i + (k + 10)  (90-deg)
  channel order k: P1 P2 P3 P4 P5 P6 E1 E2 E3 (SEM2v1.2 Table 4.3.1a/b)

Subcommands
  validate FILE --date YYYYMMDD     structural check of one downloaded day file
  inventory --downloads D --recipe-dir R   validate every pinned file, cross-file checks
  build --downloads D --recipe-dir R --data-root ROOT   emit samples + index
"""
import argparse
import collections
import hashlib
import json
import os
import sys

DATASET_ID = "ncei_poes_sem2_meped_compressed_count_codes_u8"
RECORD = 2544
MIN_RECORDS = 2600
MEP0_BASE = (1032, 1184, 1336, 1488)
MEP90_BASE = (1068, 1220, 1372, 1524)
MDF_BASE = (260, 464, 668, 872)
IHD_BASE = (216, 420, 624, 828)      # ihd[g][0..4]: sat id, year, doy, msec, altitude (4-byte BE)
MINOR_BASE = (252, 456, 660, 864)    # minor[4g+i], 2-byte BE, must equal 20*(4g+i)
CHANNEL_NAMES = ("p1", "p2", "p3", "p4", "p5", "p6", "e1", "e2", "e3")

# Emitted series: (series_id, telescope (0 or 90), channel index k)
SERIES = (
    ("meped_tel0_e1_codes_u8", 0, 6),
    ("meped_tel0_e2_codes_u8", 0, 7),
    ("meped_tel0_e3_codes_u8", 0, 8),
    ("meped_tel0_p1_codes_u8", 0, 0),
    ("meped_tel0_p2_codes_u8", 0, 1),
    ("meped_tel0_p3_codes_u8", 0, 2),
    ("meped_tel0_p6_codes_u8", 0, 5),
    ("meped_tel90_e1_codes_u8", 90, 6),
    ("meped_tel90_e2_codes_u8", 90, 7),
    ("meped_tel90_e3_codes_u8", 90, 8),
    ("meped_tel90_p1_codes_u8", 90, 0),
    ("meped_tel90_p2_codes_u8", 90, 1),
    ("meped_tel90_p3_codes_u8", 90, 2),
    ("meped_tel90_p6_codes_u8", 90, 5),
)
MIN_SAMPLE_VALUES = 1000


def be(b, off, n):
    return int.from_bytes(b[off:off + n], "big")


def read_sources(recipe_dir):
    rows = []
    with open(os.path.join(recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def record_flags(d, n, date):
    """Per-record classification. Returns (struct_ok, meped_on, meped_ifc, sat_ids, date_ok)."""
    year, doy = date
    struct_ok, meped_on, ifc, date_ok = [], [], [], []
    sat_ids = collections.Counter()
    for r in range(n):
        o = r * RECORD
        ok = be(d, o + 8, 2) <= 7
        if ok:
            for g in range(4):
                for i in range(4):
                    if be(d, o + MINOR_BASE[g] + 2 * i, 2) != 20 * (4 * g + i):
                        ok = False
                        break
                if not ok:
                    break
        if ok:
            mdf_bytes = set()
            for g in range(4):
                mdf_bytes.update(d[o + MDF_BASE[g]:o + MDF_BASE[g] + 160])
            ok = mdf_bytes <= {0, 1}
        struct_ok.append(ok)
        meped_on.append(d[o + 10] == 1)
        ifc.append(d[o + 12] == 1)
        sat_ids[be(d, o + IHD_BASE[0], 4)] += 1
        date_ok.append(be(d, o + IHD_BASE[0] + 4, 4) == year and be(d, o + IHD_BASE[0] + 8, 4) == doy)
    return struct_ok, meped_on, ifc, sat_ids, date_ok


def ymd_to_year_doy(ymd):
    import datetime as dt
    d = dt.date(int(ymd[:4]), int(ymd[4:6]), int(ymd[6:8]))
    return d.year, d.timetuple().tm_yday


def validate_file(path, ymd):
    d = open(path, "rb").read()
    if len(d) % RECORD:
        raise SystemExit(f"{path}: size {len(d)} is not a multiple of {RECORD}")
    n = len(d) // RECORD
    if n < MIN_RECORDS:
        raise SystemExit(f"{path}: only {n} records (< {MIN_RECORDS})")
    struct_ok, meped_on, ifc, sat_ids, date_ok = record_flags(d, n, ymd_to_year_doy(ymd))
    frac_struct = sum(struct_ok) / n
    frac_date = sum(date_ok) / n
    frac_on = sum(1 for a, b, c in zip(struct_ok, meped_on, ifc) if a and b and not c) / n
    if len(sat_ids) != 1:
        raise SystemExit(f"{path}: several satellite ids {dict(sat_ids)}")
    if frac_struct < 0.90:
        raise SystemExit(f"{path}: only {frac_struct:.3f} of records pass the frame/minor/mdf checks")
    if frac_date < 0.95:
        raise SystemExit(f"{path}: only {frac_date:.3f} of records carry the file date {ymd}")
    if frac_on < 0.50:
        raise SystemExit(f"{path}: MEPED on and not in IFC in only {frac_on:.3f} of records")
    sat = next(iter(sat_ids))
    return {"records": n, "sat_id": sat, "struct_ok": sum(struct_ok), "date_ok": sum(date_ok),
            "meped_usable": round(frac_on * n)}


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cmd_inventory(downloads, recipe_dir):
    rows = read_sources(recipe_dir)
    per_sat = collections.defaultdict(set)
    total = 0
    for row in rows:
        path = os.path.join(downloads, "bin", row["satellite"], row["file"])
        st = validate_file(path, row["date"].replace("-", ""))
        per_sat[row["satellite"]].add(st["sat_id"])
        total += os.path.getsize(path)
    for sat, ids in sorted(per_sat.items()):
        if len(ids) != 1:
            raise SystemExit(f"satellite {sat}: inconsistent satellite ids {sorted(ids)}")
    all_ids = [next(iter(v)) for v in per_sat.values()]
    if len(set(all_ids)) != len(all_ids):
        raise SystemExit(f"two satellites share an id: {dict((k, sorted(v)) for k, v in per_sat.items())}")
    print(f"inventory ok: {len(rows)} files, {total} bytes, satellite ids "
          + ", ".join(f"{k}={next(iter(v))}" for k, v in sorted(per_sat.items())))


def extract_day(d, n, keep_record, telescope, k):
    """Codes of one channel for one day file, record order then readout jj 0..15,
    dropping records not kept and readouts whose missing-data flag is 1."""
    base = MEP0_BASE if telescope == 0 else MEP90_BASE
    flag = k + 1 if telescope == 0 else k + 10
    vals = bytearray(16 * n)
    flags = bytearray(16 * n)
    for g in range(4):
        for i in range(4):
            jj = 4 * g + i
            vals[jj::16] = d[base[g] + 9 * i + k::RECORD][:n]
            flags[jj::16] = d[MDF_BASE[g] + 40 * i + flag::RECORD][:n]
    out = bytearray()
    dropped_mdf = 0
    for r in range(n):
        if not keep_record[r]:
            continue
        seg_v = vals[16 * r:16 * r + 16]
        seg_f = flags[16 * r:16 * r + 16]
        if any(seg_f):
            for v, f in zip(seg_v, seg_f):
                if f == 1:
                    dropped_mdf += 1
                else:
                    out.append(v)
        else:
            out += seg_v
    return bytes(out), dropped_mdf


def cmd_build(downloads, recipe_dir, data_root):
    rows = read_sources(recipe_dir)
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filtered_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for p in (index_dir, filtered_dir):
        os.makedirs(p, exist_ok=True)
    if os.path.isdir(samples_root):
        import shutil
        shutil.rmtree(samples_root)
    index_rows, file_stats, skipped = [], [], []
    totals = collections.Counter()
    series_hist = {sid: collections.Counter() for sid, _, _ in SERIES}
    for row in rows:
        ymd = row["date"].replace("-", "")
        path = os.path.join(downloads, "bin", row["satellite"], row["file"])
        d = open(path, "rb").read()
        if row.get("sha256", "-") not in ("", "-"):
            if hashlib.sha256(d).hexdigest() != row["sha256"]:
                raise SystemExit(f"{path}: sha256 mismatch with sources.tsv")
        if len(d) != int(row["size_bytes"]) or len(d) % RECORD:
            raise SystemExit(f"{path}: size mismatch")
        n = len(d) // RECORD
        struct_ok, meped_on, ifc, sat_ids, date_ok = record_flags(d, n, ymd_to_year_doy(ymd))
        keep = [a and b and not c for a, b, c in zip(struct_ok, meped_on, ifc)]
        fs = {"satellite": row["satellite"], "file": row["file"], "records": n,
              "records_kept": sum(keep),
              "records_dropped_struct": n - sum(struct_ok),
              "records_dropped_meped_off": sum(1 for a, b in zip(struct_ok, meped_on) if a and not b),
              "records_dropped_ifc": sum(1 for a, b, c in zip(struct_ok, meped_on, ifc) if a and b and c),
              "records_date_mismatch": n - sum(date_ok),
              "sat_id": next(iter(sat_ids))}
        file_stats.append(fs)
        for key in ("records", "records_kept", "records_dropped_struct", "records_dropped_meped_off",
                    "records_dropped_ifc"):
            totals[key] += fs[key]
        for series_id, tel, k in SERIES:
            codes, dropped_mdf = extract_day(d, n, keep, tel, k)
            totals["values_dropped_mdf"] += dropped_mdf
            c = collections.Counter(codes)
            if len(codes) < MIN_SAMPLE_VALUES or len(c) < 2:
                skipped.append({"series_id": series_id, "file": row["file"], "values": len(codes),
                                "distinct": len(c), "reason": "short" if len(codes) < MIN_SAMPLE_VALUES else "constant"})
                continue
            rel = os.path.join("samples", DATASET_ID, series_id, row["satellite"],
                               row["file"].replace(".bin", f"_{series_id.split('_')[1]}_{CHANNEL_NAMES[k]}.bin"))
            out = os.path.join(data_root, rel)
            os.makedirs(os.path.dirname(out), exist_ok=True)
            with open(out, "wb") as fh:
                fh.write(codes)
            series_hist[series_id].update(c)
            mode, mode_n = c.most_common(1)[0]
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": series_id, "sample_path": rel,
                "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": len(codes), "value_count": len(codes),
                "satellite": row["satellite"], "date": row["date"], "source_file": row["path"],
                "telescope_deg": tel, "channel": CHANNEL_NAMES[k].upper(),
                "records_in_file": n, "records_kept": fs["records_kept"],
                "values_dropped_mdf": dropped_mdf,
                "min": min(codes), "max": max(codes), "distinct": len(c),
                "mode_value": mode, "mode_share": round(mode_n / len(codes), 6),
                "sha256": hashlib.sha256(codes).hexdigest(),
            })
            totals["samples"] += 1
            totals["bytes"] += len(codes)
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    per_series = collections.OrderedDict()
    for series_id, _, _ in SERIES:
        hist = series_hist[series_id]
        tot = sum(hist.values())
        mode, mode_n = hist.most_common(1)[0] if tot else (None, 0)
        per_series[series_id] = {
            "sample_count": sum(1 for r in index_rows if r["series_id"] == series_id),
            "total_size_bytes": tot, "mode_value": mode,
            "mode_share": round(mode_n / tot, 4) if tot else None,
            "distinct": len(hist)}
    stats = {"totals": dict(totals), "per_series": per_series, "skipped_samples": skipped, "files": file_stats}
    with open(os.path.join(filtered_dir, "ingest_stats.json"), "w", encoding="utf-8") as fh:
        json.dump(stats, fh, indent=1, sort_keys=False)
    print(json.dumps({"totals": dict(totals), "per_series": per_series, "skipped": len(skipped)}, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("file")
    v.add_argument("--date", required=True)
    s = sub.add_parser("sha256")
    s.add_argument("file")
    i = sub.add_parser("inventory")
    i.add_argument("--downloads", required=True)
    i.add_argument("--recipe-dir", required=True)
    b = sub.add_parser("build")
    b.add_argument("--downloads", required=True)
    b.add_argument("--recipe-dir", required=True)
    b.add_argument("--data-root", required=True)
    a = ap.parse_args()
    if a.cmd == "validate":
        st = validate_file(a.file, a.date)
        print(json.dumps(st))
    elif a.cmd == "sha256":
        print(sha256_file(a.file))
    elif a.cmd == "inventory":
        cmd_inventory(a.downloads, a.recipe_dir)
    else:
        cmd_build(a.downloads, a.recipe_dir, a.data_root)


if __name__ == "__main__":
    sys.exit(main())
