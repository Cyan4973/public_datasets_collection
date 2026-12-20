#!/usr/bin/env python3
"""Independent verifier for cdaweb_reach_iridium_dosimeter_dose_rate_f64.

Does not import reachcdf.py or reach.py. Instead of following the CDF pointer
chains it scans the internal records of each downloaded prefix sequentially
from offset 8 (CDF internal records are contiguous) and requires the scan to
land exactly on the pinned range end. Values are decoded with the array
module. It then re-derives every sample (UTC-day cut, missing-value policy,
skip rules), byte-compares the sample files, recomputes every index field,
the skip list in ingest_stats.json and the manifest totals, and rejects
constant, degenerate or duplicate samples. It also requires each file's global
UDL_Source to be "PROVISIONAL" (one generation process) and every emitted
finite nonzero value to be a 6-significant-digit decimal.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import sys
import tomllib
from array import array

DATASET_ID = "cdaweb_reach_iridium_dosimeter_dose_rate_f64"
SERIES = {"X": "dose_rate_flavor_x_f64", "Y": "dose_rate_flavor_y_f64", "W": "dose_rate_flavor_w_f64",
          "Z": "dose_rate_flavor_z_f64"}
NOT_EMITTED = ("V", "U")  # Y-regime siblings, decoded but not emitted
FILL_HEX = "c65f8def8808b024"  # big-endian hex of the IEEE-754 double -1e31
UDL_SOURCE = b"PROVISIONAL"


class VerifyError(RuntimeError):
    pass


def be(b: bytes, signed: bool = True) -> int:
    return int.from_bytes(b, "big", signed=signed)


def le_doubles(b: bytes) -> array:
    a = array("d")
    a.frombytes(b)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def le_ints(b: bytes, code: str) -> array:
    a = array(code)
    a.frombytes(b)
    if sys.byteorder == "big":
        a.byteswap()
    return a


def scan(data: bytes) -> dict:
    """Sequential record scan -> {'vdr': {name: info}, 'adr': {num: name},
    'azedr': [(attr_num, var_num, dtype, nelems, value_bytes)], 'gdr': ...}."""
    if data[:8] != bytes.fromhex("cdf300010000ffff"):
        raise VerifyError("not an uncompressed CDF v3")
    off, n = 8, len(data)
    out = {"vdr": {}, "adr": {}, "azedr": [], "agredr": [], "types": []}
    while off < n:
        if off + 12 > n:
            raise VerifyError(f"truncated record header at {off}")
        size, rtype = be(data[off:off + 8]), be(data[off + 8:off + 12])
        if size < 12:
            raise VerifyError(f"bad record size {size} at {off}")
        if off + size > n:
            raise VerifyError(f"record type {rtype} at {off} (size {size}) overruns prefix end {n}")
        body = data[off + 12:off + size]
        out["types"].append(rtype)
        if rtype == 1:
            out["cdr"] = {"gdr": be(body[0:8]), "version": be(body[8:12]), "encoding": be(body[16:20]),
                          "flags": be(body[20:24])}
        elif rtype == 2:
            out["gdr"] = {"zvdr_head": be(body[8:16]), "eof": be(body[24:32]), "nr": be(body[32:36]),
                          "nz": be(body[48:52])}
        elif rtype == 8:
            name = body[72:328].split(b"\0")[0].decode("ascii")
            nd = be(body[328:332])
            dims = [be(body[332 + 4 * i:336 + 4 * i]) for i in range(nd)]
            varys = [be(body[332 + 4 * nd + 4 * i:336 + 4 * nd + 4 * i]) for i in range(nd)]
            out["vdr"][name] = {"off": off, "next": be(body[0:8]), "dtype": be(body[8:12]),
                                "maxrec": be(body[12:16]), "vxr": be(body[16:24]), "flags": be(body[32:36]),
                                "srec": be(body[36:40]), "nelems": be(body[52:56]), "num": be(body[56:60]),
                                "dims": dims, "varys": varys}
        elif rtype == 4:
            out["adr"][be(body[20:24])] = body[56:312].split(b"\0")[0].decode("ascii")
        elif rtype in (5, 9):
            rec = (be(body[8:12]), be(body[16:20]), be(body[12:16]), be(body[20:24]), body[44:])
            out["azedr" if rtype == 9 else "agredr"].append(rec)
        off += size
    if off != n:
        raise VerifyError("scan did not end on the prefix end")
    return out


def vvr_of(data: bytes, info: dict) -> bytes:
    """Single-VXR, single-VVR variable data (all MaxRec+1 records)."""
    v = info["vxr"]
    if be(data[v + 8:v + 12]) != 6:
        raise VerifyError("VXR head is not a VXR")
    nxt, nent, nused = be(data[v + 12:v + 20]), be(data[v + 20:v + 24]), be(data[v + 24:v + 28])
    if nxt != 0 or nused != 1:
        raise VerifyError(f"expected one VXR entry, got next={nxt} used={nused}")
    first = be(data[v + 28:v + 32])
    last = be(data[v + 28 + 4 * nent:v + 32 + 4 * nent])
    leaf = be(data[v + 28 + 8 * nent:v + 36 + 8 * nent])
    if first != 0 or last != info["maxrec"] or be(data[leaf + 8:leaf + 12]) != 7:
        raise VerifyError("VXR entry does not cover all records with one VVR")
    nval = info["nelems"]
    for d, vy in zip(info["dims"], info["varys"]):
        if vy:
            nval *= d
    item = {33: 8, 4: 4, 51: 1, 45: 8}[info["dtype"]]
    need = (last + 1) * nval * item
    size = be(data[leaf:leaf + 8])
    if size - 12 != need:
        raise VerifyError(f"VVR size {size} != 12 + {need}")
    return data[leaf + 12:leaf + 12 + need]


def day_start_tt2000(date: str) -> int:
    d = dt.date(int(date[:4]), int(date[4:6]), int(date[6:]))
    days = (d - dt.date(2000, 1, 1)).days
    # UTC midnight minus J2000 (12:00 TT) in calendar seconds, plus TT-UTC = 69.184 s (2017+)
    return (days * 86400 - 43200) * 10**9 + 69_184_000_000


def derive(path: str, row: dict, excluded: dict) -> tuple[list, list]:
    data = open(path, "rb").read()
    if len(data) != int(row["range_end"]):
        raise VerifyError(f"{path}: size {len(data)} != range_end {row['range_end']}")
    sc = scan(data)
    cdr, gdr = sc["cdr"], sc["gdr"]
    if cdr["version"] != 3 or cdr["encoding"] != 6 or not cdr["flags"] & 1 or gdr["nr"] != 0:
        raise VerifyError(f"{path}: unexpected CDR/GDR {cdr} {gdr}")
    if gdr["eof"] != int(row["size"]):
        raise VerifyError(f"{path}: eof {gdr['eof']} != object size {row['size']}")
    # generation process: global attribute UDL_Source (gEntry in an AgrEDR) must be PROVISIONAL
    udl_nums = [num for num, name in sc["adr"].items() if name == "UDL_Source"]
    udl = [val[:ne] for a, _e, t, ne, val in sc["agredr"] if udl_nums and a == udl_nums[0] and t in (51, 52)]
    if row.get("udl_source") != UDL_SOURCE.decode() or udl != [UDL_SOURCE]:
        raise VerifyError(f"{path}: UDL_Source {udl!r} (pinned {row.get('udl_source')!r}) is not PROVISIONAL")
    vd = sc["vdr"]
    dr, ep = vd["dose_rate"], vd["Epoch"]
    if dr["next"] != len(data) or dr["dtype"] != 45 or ep["dtype"] != 33:
        raise VerifyError(f"{path}: dose_rate/Epoch descriptor mismatch")
    if dr["flags"] & 4 or dr["srec"] or ep["flags"] & 4:
        raise VerifyError(f"{path}: compressed or sparse records")
    # chain order check: following VDRnext from the head must visit dose_rate last
    by_off = {v["off"]: k for k, v in vd.items()}
    off, order = gdr["zvdr_head"], []
    while off in by_off:
        order.append(by_off[off])
        off = vd[by_off[off]]["next"]
    if order[-1] != "dose_rate" or off != len(data):
        raise VerifyError(f"{path}: zVDR chain {order} -> {off}")
    # dose_rate FILLVAL / UNITS from AzEDR entries
    attr_num = {name: num for num, name in sc["adr"].items()}
    ent = {(a, v): (t, ne, val) for a, v, t, ne, val in sc["azedr"]}
    t, ne, val = ent[(attr_num["FILLVAL"], dr["num"])]
    if t != 45 or val[:8][::-1].hex() != FILL_HEX:
        raise VerifyError(f"{path}: dose_rate FILLVAL is not CDF_DOUBLE -1e31")
    t, ne, val = ent[(attr_num["UNITS"], dr["num"])]
    if val[:ne] != b"0.01 J / kg":
        raise VerifyError(f"{path}: dose_rate UNITS {val[:ne]!r}")
    ns = dr["dims"][0]
    if dr["dims"] != [ns, 2] or dr["varys"] != [-1, -1] and dr["varys"] != [1, 1]:
        raise VerifyError(f"{path}: dose_rate dims {dr['dims']} varys {dr['varys']}")
    ids = list(le_ints(vvr_of(data, vd["sensor_ids"]), "i"))
    fl_raw = vvr_of(data, vd["dosimeter_flavors"])
    w = vd["dosimeter_flavors"]["nelems"]
    labels = [fl_raw[i:i + w].decode("ascii").rstrip("\0 ") for i in range(0, len(fl_raw), w)]
    pinned = [(int(x[:3]), x[4], x[5]) for x in row["sensors"].split(",")]
    letters = []
    for s in range(ns):
        a, b = labels[2 * s], labels[2 * s + 1]
        if not (a.startswith("DOSE1 (Flavor ") and b.startswith("DOSE2 (Flavor ")
                and a.endswith(") in rad/second") and b.endswith(") in rad/second")):
            raise VerifyError(f"{path}: label {a!r}/{b!r}")
        letters.append((ids[s], a[14], b[14]))
    if letters != pinned:
        raise VerifyError(f"{path}: sensors/flavors differ from the pin")
    epochs = list(le_ints(vvr_of(data, ep), "q"))
    nrec = len(epochs)
    if nrec != int(row["dose_rate_records"]) or dr["maxrec"] + 1 != nrec:
        raise VerifyError(f"{path}: record count mismatch")
    start = day_start_tt2000(row["date"])
    end = start + 86400 * 10**9
    n_day = sum(1 for e in epochs if start <= e < end)
    if epochs != sorted(set(epochs)) or any(e < start for e in epochs) or epochs[-1] > end \
            or nrec - n_day > 1 or any((e - start) % (5 * 10**9) for e in epochs) or n_day > 17280:
        raise VerifyError(f"{path}: Epoch not a 5 s lattice inside the UTC day (+1 boundary record)")
    dose = vvr_of(data, dr)
    vals = le_doubles(dose)
    keep, skips = [], []
    for s, (sid, f1, f2) in enumerate(letters):
        if (f1, f2) not in {("X", "W"), ("X", "Z"), ("Y", "V"), ("Y", "U")}:
            raise VerifyError(f"{path}: unexpected flavor pairing {f1}{f2}")
        for slot, flavor in ((0, f1), (1, f2)):
            if flavor not in ("XY" if slot == 0 else "WVUZ"):
                raise VerifyError(f"{path}: flavor {flavor} in slot {slot + 1}")
            if flavor in NOT_EMITTED:
                excluded[flavor] = excluded.get(flavor, 0) + 1
                continue
            col = vals[2 * s + slot: n_day * ns * 2: ns * 2]
            raw = dose  # bit-level fill test on the stored bytes
            fill = nan = inf = 0
            good = array("d")
            for r, v in enumerate(col):
                o = (r * ns * 2 + 2 * s + slot) * 8
                if raw[o:o + 8][::-1].hex() == FILL_HEX:
                    fill += 1
                elif math.isnan(v):
                    nan += 1
                elif math.isinf(v):
                    inf += 1
                else:
                    good.append(v)
            missing = fill + nan + inf
            n = len(good)
            gb = good.tobytes() if sys.byteorder == "little" else None
            if gb is None:
                g2 = array("d", good)
                g2.byteswap()
                gb = g2.tobytes()
            distinct = len(set(gb[i:i + 8] for i in range(0, len(gb), 8)))
            top = 0
            if n:
                cnt: dict = {}
                for i in range(0, len(gb), 8):
                    k = gb[i:i + 8]
                    cnt[k] = cnt.get(k, 0) + 1
                top = max(cnt.values())
            if n == 0:
                reason = "all_missing"
            elif missing * 10 > n_day:
                reason = "missing_fraction_gt_0.10"
            elif n < 1000:
                reason = "fewer_than_1000_values"
            elif distinct < 50:
                reason = "fewer_than_50_distinct"
            elif top * 5 > 4 * n:
                reason = "one_value_share_gt_0.80"
            else:
                reason = ""
            info = {"date": row["date"], "sensor_id": sid, "slot": f"DOSE{slot + 1}", "flavor": flavor,
                    "day_records": n_day, "kept": n, "missing_fill": fill, "missing_nan": nan,
                    "missing_inf": inf}
            if reason:
                skips.append(dict(info, reason=reason))
            else:
                off = [v for v in good if v != 0.0 and float(f"{v:.5e}") != v]
                if off:
                    raise VerifyError(f"{path}: sensor {sid} DOSE{slot + 1}: {len(off)} emitted values (e.g. "
                                      f"{off[0]!r}) are not 6-significant-digit decimals")
                keep.append(dict(info, bytes=gb, distinct=distinct, top=top, values=good))
    return keep, skips


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--min-samples", type=int, default=20)
    a = ap.parse_args()
    root = a.data_root
    with open(os.path.join(a.recipe_dir, "sources.tsv"), encoding="utf-8") as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        rows = [dict(zip(hdr, line.rstrip("\n").split("\t"))) for line in fh]
    idx_path = os.path.join(root, "index", DATASET_ID, "samples.jsonl")
    index = {}
    for line in open(idx_path, encoding="utf-8"):
        r = json.loads(line)
        if r["sample_path"] in index:
            raise VerifyError(f"duplicate index row {r['sample_path']}")
        index[r["sample_path"]] = r
    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "ingest_stats.json"), encoding="utf-8"))
    seen, all_skips, hashes, excluded = set(), [], {}, {}
    totals = {s: [0, 0] for s in SERIES.values()}
    for row in rows:
        path = os.path.join(root, "downloads", DATASET_ID, "cdf", os.path.basename(row["key"]) + ".prefix")
        keep, skips = derive(path, row, excluded)
        all_skips += skips
        for k in keep:
            series = SERIES[k["flavor"]]
            rel = f"samples/{DATASET_ID}/{series}/reach{k['sensor_id']}_{row['date']}_" \
                  f"{k['slot'].lower()}_{k['flavor'].lower()}.bin"
            if rel not in index:
                raise VerifyError(f"missing index row {rel}")
            got = open(os.path.join(root, rel), "rb").read()
            if got != k["bytes"]:
                raise VerifyError(f"{rel}: bytes differ from the independent re-derivation")
            vals = k["values"]
            n = len(vals)
            h = hashlib.sha256(got).hexdigest()
            if h in hashes:
                raise VerifyError(f"{rel}: duplicate of {hashes[h]}")
            hashes[h] = rel
            if k["distinct"] < 50 or min(vals) == max(vals):
                raise VerifyError(f"{rel}: degenerate sample")
            want = {
                "dataset_id": DATASET_ID, "series_id": series, "sample_path": rel, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": len(got), "value_count": n, "sha256": h,
                "date_utc": row["date"], "sensor_id": k["sensor_id"], "dosimeter_slot": k["slot"],
                "flavor": k["flavor"], "source_key": row["key"], "day_records": k["day_records"],
                "missing_fill": k["missing_fill"], "missing_nan": k["missing_nan"],
                "missing_inf": k["missing_inf"], "distinct_values": k["distinct"],
                "top_value_share": round(k["top"] / n, 6),
                "zero_fraction": round(sum(1 for v in vals if v == 0.0) / n, 6),
                "negative_values": sum(1 for v in vals if v < 0.0), "min": min(vals), "max": max(vals),
            }
            ir = index[rel]
            if ir != want:
                diff = {f: (ir.get(f), want.get(f)) for f in set(ir) | set(want) if ir.get(f) != want.get(f)}
                raise VerifyError(f"{rel}: index row differs: {diff}")
            seen.add(rel)
            totals[series][0] += 1
            totals[series][1] += len(got)
        print(f"{row['date']}: kept={len(keep)} skipped={len(skips)}", flush=True)
    if set(index) != seen:
        raise VerifyError(f"index rows without a derivation: {sorted(set(index) - seen)[:5]}")
    for series in SERIES.values():
        d = os.path.join(root, "samples", DATASET_ID, series)
        on_disk = {f"samples/{DATASET_ID}/{series}/{f}" for f in os.listdir(d)}
        extra = {p for p in on_disk if p not in seen}
        if extra:
            raise VerifyError(f"stray files in {d}: {sorted(extra)[:5]}")
    want_skips = [{k: v for k, v in s.items()} for s in all_skips]
    if stats["excluded_sibling_flavor_columns"] != excluded:
        raise VerifyError("ingest_stats.json excluded-column counts differ from the re-derivation")
    if stats["skips"] != want_skips or stats["samples"] != len(seen) or stats["skipped"] != len(all_skips):
        raise VerifyError("ingest_stats.json skip list / counts differ from the re-derivation")
    man = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))
    mseries = {s["id"]: s for s in man["series"]}
    for series, (cnt, size) in totals.items():
        m = mseries.get(series)
        if m is None or m["sample_count"] != cnt or m["total_size_bytes"] != size:
            raise VerifyError(f"manifest {series}: sample_count/total_size_bytes "
                              f"{m and (m['sample_count'], m['total_size_bytes'])} != realized {(cnt, size)}")
        if cnt < a.min_samples:
            raise VerifyError(f"{series}: only {cnt} samples")
        print(f"series {series}: samples={cnt} bytes={size}")
    if set(mseries) != set(SERIES.values()):
        raise VerifyError("manifest series set differs")
    print(f"verify ok: samples={len(seen)} skipped={len(all_skips)} bytes={sum(t[1] for t in totals.values())}")


if __name__ == "__main__":
    try:
        main()
    except (VerifyError, KeyError, OSError) as exc:
        print(f"VERIFY FAILED: {exc!r}", file=sys.stderr)
        sys.exit(1)
