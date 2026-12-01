"""Independent verification of the MAVEN ROSE TNF DT16 samples.

Does not import tnf.py or build.py: the label is parsed with regular
expressions (not ElementTree), records are decoded with struct.unpack_from at
the label-declared offsets, and the selection policy is re-implemented here.

usage: verify.py <recipe_dir> <data_root>
"""

import collections
import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib
from datetime import date

DATASET_ID = "pds_ppi_maven_rose_tnf_carrier_frequency_observable_f64"
SERIES_ID = "rcv_carr_obs_twoway_xband_f64"
REC = 220
MIN_RECORDS = 1000
FAIL = []


def fail(msg):
    FAIL.append(msg)
    print(f"FAIL {msg}", file=sys.stderr)


def read_tsv(path):
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        return [dict(zip(head, line.rstrip("\n").split("\t"))) for line in fh if line.strip()]


def tag(text, name):
    m = re.search(rf"<{name}(?:\s[^>]*)?>\s*([^<]*?)\s*</{name}>", text)
    return None if m is None else m.group(1)


def dt16_layout(label_text):
    blocks = re.findall(r"<Table_Binary>(.*?)</Table_Binary>", label_text, re.S)
    hits = [b for b in blocks if re.search(r"<name>[^<]*\(Data Type 16\)\s*</name>", b)]
    if len(hits) != 1:
        raise ValueError(f"{len(hits)} DT16 tables")
    b = hits[0]
    head = b.split("<Record_Binary>")[0]
    offset = int(tag(head, "offset"))
    records = int(tag(head, "records"))
    reclen = int(tag(b.split("<Group_Field_Binary>")[0], "record_length"))
    fields = {}
    for g in re.findall(r"<Group_Field_Binary>(.*?)</Group_Field_Binary>", b, re.S):
        gloc = int(tag(g, "group_location"))
        for fb in re.findall(r"<Field_Binary>(.*?)</Field_Binary>", g, re.S):
            nm = tag(fb, "name")
            loc = int(tag(fb, "field_location"))
            fields.setdefault(nm, (gloc + loc - 2, tag(fb, "data_type"), int(tag(fb, "field_length"))))
    return offset, records, reclen, fields


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    dl = os.path.join(data_root, "downloads", DATASET_ID)
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    sources = read_tsv(os.path.join(recipe_dir, "sources.tsv"))
    if len(sources) != 584:
        fail(f"sources.tsv has {len(sources)} rows")
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(line) for line in fh if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        fail("duplicate sample_path in index")

    need = {
        "SFDU Control Authority": (0, "ASCII_String", 4),
        "SFDU Length": (12, "UnsignedMSB8", 8),
        "Format Code": (31, "UnsignedByte", 1),
        "secondary_chdo_type": (32, "UnsignedMSB2", 2),
        "secondary_chdo_length": (34, "UnsignedMSB2", 2),
        "year": (44, "UnsignedMSB2", 2),
        "doy": (46, "UnsignedMSB2", 2),
        "sec": (48, "IEEE754MSBDouble", 8),
        "dl_dss_id": (82, "UnsignedByte", 1),
        "dl_chan_num": (84, "UnsignedByte", 1),
        "prdx_mode": (85, "UnsignedByte", 1),
        "ul_prdx_stn": (86, "UnsignedByte", 1),
        "carr_lock_stat": (97, "UnsignedByte", 1),
        "vld_dl_band": (115, "UnsignedByte", 1),
        "chdo_type": (160, "UnsignedMSB2", 2),
        "chdo_length": (162, "UnsignedMSB2", 2),
        "obs_cnt_time": (190, "IEEE754MSBSingle", 4),
        "rcv_carr_obs": (194, "IEEE754MSBDouble", 8),
    }
    expected_paths = set()
    seen_sha = {}
    for s in sources:
        name = os.path.basename(s["rel_stem"])
        with open(os.path.join(dl, "labels", name + ".xml"), encoding="utf-8") as fh:
            text = fh.read()
        try:
            off, nrec, reclen, fields = dt16_layout(text)
        except Exception as exc:
            fail(f"{name}: label parse {exc}")
            continue
        if reclen != REC:
            fail(f"{name}: record_length {reclen}")
            continue
        bad = [k for k, v in need.items() if fields.get(k) != v]
        if bad:
            fail(f"{name}: label layout drift {bad}")
            continue
        o = {k: v[0] for k, v in need.items()}
        with open(os.path.join(dl, "dt16", name + ".dt16.bin"), "rb") as fh:
            blob = fh.read()
        if len(blob) != nrec * REC:
            fail(f"{name}: table size {len(blob)} != {nrec}x{REC}")
            continue
        groups = {}
        prev = {}  # per (dl_dss_id, dl_chan_num) stream: channels may interleave
        ok = True
        for i in range(nrec):
            base = i * REC
            if blob[base:base + 4] != b"NJPL" or blob[base + o["Format Code"]] != 16 \
                    or struct.unpack_from(">Q", blob, base + 12)[0] != 200 \
                    or struct.unpack_from(">HH", blob, base + 32) != (134, 124) \
                    or struct.unpack_from(">HH", blob, base + 160) != (10, 56):
                fail(f"{name}: record {i} header invalid")
                ok = False
                break
            yr, dy = struct.unpack_from(">HH", blob, base + o["year"])
            sec = struct.unpack_from(">d", blob, base + o["sec"])[0]
            t = ((date(yr, 1, 1) - date(2000, 1, 1)).days + dy - 1) * 86400.0 + sec
            dss = blob[base + o["dl_dss_id"]]
            key = (dss, blob[base + o["dl_chan_num"]])
            if key in prev and t <= prev[key]:
                fail(f"{name}: record {i} time not increasing in stream {key}")
                ok = False
                break
            prev[key] = t
            v = struct.unpack_from(">d", blob, base + o["rcv_carr_obs"])[0]
            keep = (blob[base + o["vld_dl_band"]] == 2
                    and blob[base + o["prdx_mode"]] == 2
                    and blob[base + o["ul_prdx_stn"]] == dss
                    and blob[base + o["carr_lock_stat"]] == 4
                    and struct.unpack_from(">f", blob, base + o["obs_cnt_time"])[0] == 1.0
                    and math.isfinite(v) and -8.5e9 <= v <= -8.4e9)
            if keep:
                groups.setdefault(key, []).append((t, blob[base + o["rcv_carr_obs"]:base + o["rcv_carr_obs"] + 8]))
        if not ok:
            continue
        # one receiver channel per (product, station): most kept records wins,
        # tie -> lowest channel; a dropped channel must not carry >= MIN_RECORDS
        # time tags absent from the winner
        per_dss = collections.defaultdict(list)
        for (dss, chan), recs in groups.items():
            if len(recs) >= MIN_RECORDS:
                per_dss[dss].append((len(recs), chan))
        winners = {}
        for dss, lst in per_dss.items():
            lst.sort(key=lambda x: (-x[0], x[1]))
            winners[dss] = lst[0][1]
            wt = {x[0] for x in groups[(dss, lst[0][1])]}
            for _, chan in lst[1:]:
                uniq = sum(1 for x in groups[(dss, chan)] if x[0] not in wt)
                if uniq >= MIN_RECORDS:
                    fail(f"{name}: DSS {dss} ch {chan} has {uniq} time tags not in emitted ch {lst[0][1]}")
        product_times = []
        for (dss, chan), recs in groups.items():
            if len(recs) < MIN_RECORDS or winners.get(dss) != chan:
                continue
            raws = [x[1] for x in recs]
            product_times.append((f"dss{dss:02d}_ch{chan:02d}", {x[0] for x in recs}))
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{name}_dss{dss:02d}_ch{chan:02d}.f64")
            expected_paths.add(rel)
            want = b"".join(r[::-1] for r in raws)  # big-endian -> little-endian, bytes only
            path = os.path.join(data_root, rel)
            if not os.path.exists(path):
                fail(f"missing sample {rel}")
                continue
            with open(path, "rb") as fh:
                got = fh.read()
            if got != want:
                fail(f"{rel}: bytes differ from independent decode")
                continue
            row = by_path.get(rel)
            if row is None:
                fail(f"{rel}: not in index")
                continue
            n = len(raws)
            vals = struct.unpack(f"<{n}d", got)
            checks = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
                "bit_width": 64, "float_format": "ieee754", "endianness": "little",
                "element_size_bytes": 8, "sample_size_bytes": 8 * n, "value_count": n,
                "dl_dss_id": dss, "dl_chan_num": chan, "min": min(vals), "max": max(vals),
                "sha256": hashlib.sha256(got).hexdigest(), "product_id": s["product_id"],
            }
            for k, v in checks.items():
                if row.get(k) != v:
                    fail(f"{rel}: index {k}={row.get(k)!r} expected {v!r}")
            distinct = len(set(vals))
            top = collections.Counter(vals).most_common(1)[0][1]
            if distinct < 1000 or top > n // 2:
                fail(f"{rel}: degenerate (distinct={distinct}, top_count={top})")
            if max(vals) - min(vals) <= 0.0:
                fail(f"{rel}: constant")
            sha = checks["sha256"]
            if sha in seen_sha:
                fail(f"{rel}: duplicate content of {seen_sha[sha]}")
            seen_sha[sha] = rel
        # cross-sample near-duplicate guard within a product
        for a in range(len(product_times)):
            for b in range(a + 1, len(product_times)):
                (na, ta), (nb, tb) = product_times[a], product_times[b]
                shared = len(ta & tb)
                if shared > 0.5 * min(len(ta), len(tb)):
                    fail(f"{name}: samples {na} and {nb} share {shared} time tags (>50%)")

    if set(by_path) != expected_paths:
        fail(f"index/sample set mismatch: extra={sorted(set(by_path) - expected_paths)[:5]} "
             f"missing={sorted(expected_paths - set(by_path))[:5]}")
    on_disk = set()
    sdir = os.path.join(data_root, "samples", DATASET_ID)
    for root, _, files in os.walk(sdir):
        for f in files:
            on_disk.add(os.path.relpath(os.path.join(root, f), data_root))
    if on_disk != expected_paths:
        fail("files on disk differ from expected samples")

    series = [x for x in manifest.get("series", []) if x["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    else:
        m = series[0]
        total = sum(r["sample_size_bytes"] for r in index)
        if m["sample_count"] != len(index) or m["total_size_bytes"] != total:
            fail(f"manifest totals {m['sample_count']}/{m['total_size_bytes']} != realized {len(index)}/{total}")
    counts = sorted(r["value_count"] for r in index)
    if not counts or sum(counts) < 10000 or counts[len(counts) // 2] < 1000:
        fail("acceptance floor not met")
    if sum(8 * c for c in counts) > 1_000_000_000:
        fail("primary output above 1 GB")
    if FAIL:
        print(f"verify FAILED with {len(FAIL)} problem(s)", file=sys.stderr)
        sys.exit(1)
    print(f"verify_ok samples={len(index)} values={sum(counts)} bytes={8 * sum(counts)} "
          f"median_values={counts[len(counts) // 2]} min_values={counts[0]} max_values={counts[-1]}")


if __name__ == "__main__":
    main()
