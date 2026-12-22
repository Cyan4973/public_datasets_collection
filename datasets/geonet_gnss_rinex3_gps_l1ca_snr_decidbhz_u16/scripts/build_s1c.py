#!/usr/bin/env python3
"""Build GPS L1 C/A S1C (deci-dB-Hz, uint16 LE) samples from GeoNet RINEX 3 files.

Subcommands:
  selftest                          synthetic RINEX 3 round-trip of rnx3s1c
  check-downloads --repo-root R --data-dir D --sources S
                                    full header parse of every downloaded file
  build --repo-root R --data-dir D --sources S
                                    one sample per qualifying station-day
"""
import argparse
import gzip
import hashlib
import json
import os
import shutil
import struct
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import rnx3s1c  # noqa: E402

DATASET_ID = "geonet_gnss_rinex3_gps_l1ca_snr_decidbhz_u16"
SERIES_ID = "gps_l1ca_s1c_decidbhz_u16"


def read_sources(path):
    rows = []
    with open(path) as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            vals = line.rstrip("\n").split("\t")
            if len(vals) != len(cols):
                raise SystemExit("FATAL: bad sources.tsv row: %r" % line[:120])
            rows.append(dict(zip(cols, vals)))
    return rows


def data_root(repo_root, data_dir):
    return data_dir if os.path.isabs(data_dir) else os.path.join(repo_root, data_dir)


def local_file(root, row):
    return os.path.join(root, "downloads", DATASET_ID, "obs", row["year"], row["doy"],
                        os.path.basename(row["key"]))


# ----------------------------------------------------------------- selftest
def _hdr(text, label):
    return "%-60s%-20s\n" % (text, label)


def synth_file(path, g_types, epochs, receiver="TRIMBLE NETR9", unit="DBHZ", day=(2024, 1, 1)):
    """epochs: list of (sec, flag, [(sat, {type: value_str})], extra_lines)."""
    lines = [_hdr("     3.05           OBSERVATION DATA    M (MIXED)", "RINEX VERSION / TYPE"),
             _hdr("SYNT00NZL", "MARKER NAME"),
             _hdr("%-20s%-20s%-20s" % ("123", receiver, "5.45"), "REC # / TYPE / VERS")]
    # G obs types with continuation lines (13 per line)
    first = True
    for i in range(0, len(g_types), 13):
        chunk = g_types[i:i + 13]
        head = "G  %3d" % len(g_types) if first else "      "
        lines.append(_hdr(head + "".join(" %3s" % t for t in chunk), "SYS / # / OBS TYPES"))
        first = False
    lines.append(_hdr("R    2 C1C S1C", "SYS / # / OBS TYPES"))
    lines.append(_hdr(unit, "SIGNAL STRENGTH UNIT"))
    lines.append(_hdr("    30.000", "INTERVAL"))
    lines.append(_hdr("  %4d    %2d    %2d     0    0    0.0000000     GPS" % day, "TIME OF FIRST OBS"))
    lines.append(_hdr("", "END OF HEADER"))
    for sec, flag, recs, extra in epochs:
        hh, rem = divmod(sec, 3600)
        mi, ss = divmod(rem, 60)
        y, m, d = day
        if hh >= 24:
            d += 1
            hh -= 24
        lines.append("> %4d %02d %02d %02d %02d %10.7f  %d%3d\n"
                     % (y, m, d, hh, mi, ss, flag, len(recs) + len(extra)))
        for sat, vals in recs:
            body = sat
            for t in (g_types if sat[0] == "G" else ["C1C", "S1C"]):
                v = vals.get(t)
                body += ("%14s  " % v) if v is not None else " " * 16
            lines.append(body.rstrip() + "\n")
        lines.extend(extra)
    with gzip.open(path, "wt", encoding="ascii") as fh:
        fh.writelines(lines)


def selftest():
    tmp = tempfile.mkdtemp(prefix="geonet_s1c_selftest_")
    try:
        g_types = ["C1C", "C2W", "C5X", "L1C", "L2W", "L5X", "C1X", "L1X", "D1C", "C2X",
                   "L2X", "D2X", "C1P", "S1C", "S2W"]  # S1C at 13 -> continuation line
        ep = []
        ep.append((0, 0, [("G05", {"C1C": "20386919.430", "S1C": "48.100", "S2W": "40.600"}),
                          ("G11", {"C1C": "22569089.883", "S1C": "45.800"}),   # S2W blank, short line
                          ("R01", {"C1C": "20117493.336", "S1C": "46.800"})], []))
        ep.append((30, 0, [("G05", {"C1C": "20386523.508", "S1C": "48.200"}),
                           ("G11", {"C1C": "22581481.969"}),                    # S1C blank -> skipped
                           ("G02", {"S1C": "25.000", "S2W": "9.900"})], []))
        ep.append((45, 0, [("G05", {"S1C": "47.000"})], []))                     # off 30-s grid
        ep.append((60, 4, [], ["                                                            COMMENT             \n"]))
        ep.append((60, 0, [("G05", {"S1C": "47.900"}), ("G02", {"S1C": "26.100"})], []))
        ep.append((60, 0, [("G05", {"S1C": "40.000"})], []))                     # repeated epoch
        ep.append((86400, 0, [("G05", {"S1C": "41.000"})], []))                  # next day
        p = os.path.join(tmp, "a.rnx.gz")
        synth_file(p, g_types, ep)
        h, pp, st = rnx3s1c.extract_s1c(p, 2024, 1)
        assert h["s1c_index"] == 13, h["s1c_index"]
        assert pp == {5: [481, 482, 479], 11: [458], 2: [250, 261]}, pp
        assert st["epochs"] == 3 and st["skipped_epochs"] == 3 and st["blank"] == 1, st
        assert st["event_records"] == 1, st
        # off-lattice value must reject the whole file
        p2 = os.path.join(tmp, "b.rnx.gz")
        synth_file(p2, g_types, [(0, 0, [("G05", {"S1C": "48.125"})], [])])
        try:
            rnx3s1c.extract_s1c(p2, 2024, 1)
            raise AssertionError("off-lattice accepted")
        except ValueError as e:
            assert str(e) == "offlattice"
        # receiver / unit / missing S1C
        p3 = os.path.join(tmp, "c.rnx.gz")
        synth_file(p3, g_types, [], receiver="SEPT POLARX5")
        try:
            rnx3s1c.extract_s1c(p3, 2024, 1)
            raise AssertionError("receiver accepted")
        except rnx3s1c.RinexError as e:
            assert "receiver_other" in str(e)
        p4 = os.path.join(tmp, "d.rnx.gz")
        synth_file(p4, ["C1C", "L1C", "S2W"], [])
        try:
            rnx3s1c.extract_s1c(p4, 2024, 1)
            raise AssertionError("missing S1C accepted")
        except rnx3s1c.RinexError as e:
            assert "no_gps_s1c" in str(e)
        # prefix classification (truncated gzip)
        import discover_probe
        blob = open(p, "rb").read()
        cls = discover_probe.classify(blob, 2024, 1)
        assert cls["selection"] == "keep" and cls["s1c_index"] == "13", cls
        cls = discover_probe.classify(blob[:60], 2024, 1)
        assert cls["selection"] != "keep", cls
        print("selftest ok")
    finally:
        shutil.rmtree(tmp)


# ------------------------------------------------------------ check-downloads
def check_downloads(args):
    root = data_root(args.repo_root, args.data_dir)
    bad = 0
    rows = read_sources(args.sources)
    for row in rows:
        path = local_file(root, row)
        lines = []
        with gzip.open(path, "rb") as fh:
            for raw in fh:
                lines.append(raw.decode("ascii", "replace"))
                if raw[60:73] == b"END OF HEADER" or len(lines) > 5000:
                    break
        try:
            h = rnx3s1c.parse_header_lines(lines)
            reason = rnx3s1c.header_reject_reason(h, int(row["year"]), int(row["doy"]))
        except rnx3s1c.RinexError as e:
            reason = "malformed:%s" % e
            h = None
        if reason or h["receiver_type"] != row["receiver_type"] or str(h["s1c_index"]) != row["s1c_index"]:
            print("BAD %s reason=%s" % (row["key"], reason or "header differs from sources.tsv"))
            bad += 1
    if bad:
        raise SystemExit("FATAL: %d downloaded files fail the header check" % bad)
    print("check-downloads ok files=%d" % len(rows))


# -------------------------------------------------------------------- build
def build(args):
    root = data_root(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    flt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, flt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin"):
            os.remove(os.path.join(out_dir, name))
    rows.sort(key=lambda r: (r["year"], r["doy"], r["station"]))
    index, segs, decisions = [], [], []
    for row in rows:
        path = local_file(root, row)
        year, doy = int(row["year"]), int(row["doy"])
        if os.path.getsize(path) != int(row["size_bytes"]):
            raise SystemExit("FATAL: size mismatch %s" % path)
        dec = {"year": row["year"], "doy": row["doy"], "station": row["station"],
               "receiver_type": row["receiver_type"], "receiver_fw": row["receiver_fw"],
               "decision": "", "values": 0, "prns": 0, "min": "", "max": "", "distinct": 0}
        try:
            h, pp, st = rnx3s1c.extract_s1c(path, year, doy)
        except rnx3s1c.RinexError as e:
            dec["decision"] = "drop_structure:%s" % str(e).split(" ")[0]
            decisions.append(dec)
            continue
        except ValueError as e:
            dec["decision"] = "drop_value_%s" % e
            decisions.append(dec)
            continue
        prns = sorted(pp)
        vals = [v for p in prns for v in pp[p]]
        dec.update({"values": len(vals), "prns": len(prns),
                    "min": min(vals) if vals else "", "max": max(vals) if vals else "",
                    "distinct": len(set(vals))})
        if len(vals) < rnx3s1c.MIN_VALUES:
            dec["decision"] = "drop_few_values"
        elif len(prns) < rnx3s1c.MIN_PRNS:
            dec["decision"] = "drop_few_prns"
        else:
            dec["decision"] = "keep"
        decisions.append(dec)
        if dec["decision"] != "keep":
            continue
        name = "%s%s_%s.bin" % (row["year"], row["doy"], row["station"])
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        blob = struct.pack("<%dH" % len(vals), *vals)
        with open(os.path.join(root, rel), "wb") as fh:
            fh.write(blob)
        off, seg = 0, []
        for p in prns:
            seg.append({"prn": "G%02d" % p, "offset": off, "count": len(pp[p])})
            off += len(pp[p])
        segs.append({"sample_path": rel, "segments": seg})
        index.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(blob), "value_count": len(vals),
            "min": min(vals), "max": max(vals), "sha256": hashlib.sha256(blob).hexdigest(),
            "station": row["station"], "year": year, "doy": doy,
            "receiver_type": row["receiver_type"], "receiver_fw": row["receiver_fw"],
            "gps_prns": len(prns), "epochs": st["epochs"],
            "source_key": row["key"], "source_etag": row["etag"]})
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in index:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(os.path.join(flt_dir, "segments.jsonl"), "w") as fh:
        for r in segs:
            fh.write(json.dumps(r) + "\n")
    cols = ["year", "doy", "station", "receiver_type", "receiver_fw", "decision",
            "values", "prns", "min", "max", "distinct"]
    with open(os.path.join(flt_dir, "station_days.tsv"), "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for d in decisions:
            fh.write("\t".join(str(d[c]) for c in cols) + "\n")
    tally = {}
    for d in decisions:
        tally[d["decision"]] = tally.get(d["decision"], 0) + 1
    total_bytes = sum(r["sample_size_bytes"] for r in index)
    total_vals = sum(r["value_count"] for r in index)
    print("decisions", json.dumps(tally, sort_keys=True))
    print("build ok samples=%d values=%d bytes=%d" % (len(index), total_vals, total_bytes))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "check-downloads", "build"])
    ap.add_argument("--repo-root")
    ap.add_argument("--data-dir")
    ap.add_argument("--sources")
    args = ap.parse_args()
    if args.cmd == "selftest":
        selftest()
    elif args.cmd == "check-downloads":
        check_downloads(args)
    else:
        build(args)


if __name__ == "__main__":
    main()
