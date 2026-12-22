#!/usr/bin/env python3
"""Independent verifier for dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16.

usage: verify_samples.py <recipe_dir> <data_root>

Re-derives every sample from householdvoltage.csv without the build module:
str-split parsing, datetime-module consistency check of the datetime column
against the epoch timestamp, the same pinned 26_A quarantine rule,
decimal.Decimal voltage parsing with ROUND_HALF_UP to 0.1 V, dict-of-lists
grouping by (id, MAC), a stable sort on (timestamp) and duplicate removal on (timestamp,
exact source voltage). Then checks samples byte for byte, the index, the
deployment table, the manifest counts, the floors and degeneracy rules, and
that no MAC address leaks into any output file.
"""
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import tomllib
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP

DATASET_ID = "dataverse_jacome_pqmea_household_mains_rms_voltage_decivolt_u16"
SERIES_ID = "pqmea_household_mains_rms_voltage_decivolt_u16"
FILE_SIZE = 265990142
FILE_MD5 = "62325ed21f015342eca79138ca80de38"
ID_OK = re.compile(r"[0-9]+_[AB]")
ID_TOKEN = re.compile(r"[0-9A-Za-z_]+")
VOLT_OK = re.compile(r"[0-9]{1,3}\.[0-9]{1,3}")
FREQ_OK = re.compile(r"[0-9]{1,2}\.[0-9]{1,3}")
MAC_OK = re.compile(r"[0-9A-F]{2}(:[0-9A-F]{2}){5}")
MAC_ANY = re.compile(r"[0-9A-Fa-f]{2}(:[0-9A-Fa-f]{2}){5}")
EPOCH = re.compile(r"1[0-9]{12}")
TENTH = Decimal("0.1")
OFFSETS = {timedelta(hours=8), timedelta(hours=7)}       # PST / PDT
STUDY = (datetime(2016, 11, 1, tzinfo=timezone.utc), datetime(2017, 4, 1, tzinfo=timezone.utc))
Q_ID = "26_A"
Q_LO = int(datetime(2016, 12, 10, 22, 47, tzinfo=timezone.utc).timestamp() * 1000)
Q_HI = int(datetime(2016, 12, 12, 1, 14, tzinfo=timezone.utc).timestamp() * 1000)
MIN_VALUES = 10000


def parse_local(dts):
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S"):
        try:
            d = datetime.strptime(dts, fmt)
        except ValueError:
            continue
        # strptime accepts 1-digit fields; require the exact printed shape
        if d.strftime(fmt) == dts:
            return d.replace(tzinfo=timezone.utc)
    return None


def wellformed(sid, dts, freq, volt, ts, mac):
    if not (ID_TOKEN.fullmatch(sid) and FREQ_OK.fullmatch(freq) and VOLT_OK.fullmatch(volt)
            and EPOCH.fullmatch(ts) and MAC_OK.fullmatch(mac)):
        return False
    d = parse_local(dts)
    if d is None:
        return False
    utc = datetime.fromtimestamp(int(ts) // 1000, tz=timezone.utc).replace(microsecond=(int(ts) % 1000) * 1000)
    return utc - d in OFFSETS


def locate(rec):
    sid, dts, freq, volt, ts, mac = rec
    for tok in [ts] + [x for i, x in enumerate(rec) if i != 4]:
        if EPOCH.fullmatch(tok):
            t = datetime.fromtimestamp(int(tok) // 1000, tz=timezone.utc)
            if STUDY[0] <= t < STUDY[1]:
                return int(tok)
    d = parse_local(dts)
    if d is not None and STUDY[0] <= d + timedelta(hours=8) < STUDY[1]:
        return int((d + timedelta(hours=8)).timestamp() * 1000)
    return None


def fail(msg):
    raise SystemExit(f"VERIFY FATAL: {msg}")


def main(recipe_dir, data_root):
    csv_path = os.path.join(data_root, "downloads", DATASET_ID, "householdvoltage.csv")
    if os.path.getsize(csv_path) != FILE_SIZE:
        fail("download size mismatch")
    h = hashlib.md5()
    with open(csv_path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 22), b""):
            h.update(chunk)
    if h.hexdigest() != FILE_MD5:
        fail("download md5 mismatch")

    # ---- independent parse (plain str split: the corrupted rows contain stray
    # quote characters, so the csv module would merge lines)
    rows = defaultdict(list)     # (id, MAC) -> [(ts, Decimal voltage)]
    quarantined = Counter()
    sentinel = Counter()
    excluded = Counter()
    n_rows = n_malformed = 0
    dec_cache = {}
    with open(csv_path, encoding="latin-1", newline="") as fh:
        for line in fh:
            line = line.rstrip("\r\n")
            if not line:
                continue
            rec = line.split(",")
            if len(rec) != 6:
                fail(f"row with {len(rec)} fields")
            n_rows += 1
            sid, dts, freq, volt, ts, mac = rec
            if not wellformed(sid, dts, freq, volt, ts, mac):
                t = locate(rec)
                if "".join(c for c in sid if c.isascii() and (c.isalnum() or c == "_")) != Q_ID \
                        or t is None or not (Q_LO <= t <= Q_HI):
                    fail(f"malformed row outside quarantine: {line[:120]!r}")
                n_malformed += 1
                continue
            if not ID_OK.fullmatch(sid):
                excluded[sid] += 1
                continue
            key = (sid, mac)
            if sid == Q_ID and Q_LO <= int(ts) <= Q_HI:
                quarantined[key] += 1
                continue
            if volt == "70.35" and freq == "0.000":
                sentinel[key] += 1
                continue
            d = dec_cache.get(volt)
            if d is None:
                d = dec_cache[volt] = Decimal(volt)
            rows[key].append((int(ts), d))

    derived = {}
    for key, lst in rows.items():
        lst_sorted = sorted(lst, key=lambda r: r[0])   # stable
        seen = set()
        vals = []
        dup = requant = 0
        for t, v in lst_sorted:
            if (t, v) in seen:
                dup += 1
                continue
            seen.add((t, v))
            q = v.quantize(TENTH, rounding=ROUND_HALF_UP)
            if q != v:
                requant += 1
            vals.append(int(q * 10))
        derived[key] = (vals, dup, requant, lst_sorted[0][0], lst_sorted[-1][0])

    by_id = defaultdict(list)
    for key in derived:
        by_id[key[0]].append(key)
    expected = {}
    for sid, keys in by_id.items():
        keys.sort(key=lambda k: (derived[k][3], k[1]))
        for i, k in enumerate(keys, 1):
            expected[f"{sid}_d{i}"] = k

    # ---- deployment table
    tsv = os.path.join(data_root, "filtered", DATASET_ID, "deployments.tsv")
    with open(tsv, newline="") as fh:
        table = list(csv.DictReader(fh, delimiter="\t"))
    if {r["sample"] for r in table} != set(expected):
        fail(f"deployment table names differ: {sorted(set(expected) ^ {r['sample'] for r in table})}")
    kept = {}
    for r in table:
        key = expected[r["sample"]]
        vals, dup, requant, t0, t1 = derived[key]
        if int(r["values"]) != len(vals) or int(r["duplicates_dropped"]) != dup \
                or int(r["requantized"]) != requant or int(r["first_ts_ms"]) != t0 \
                or int(r["last_ts_ms"]) != t1 or int(r["quarantined_rows"]) != quarantined.get(key, 0) \
                or int(r["sentinel_rows"]) != sentinel.get(key, 0) \
                or int(r["rows_raw"]) != len(rows[key]):
            fail(f"deployment table row {r['sample']} disagrees with re-derivation")
        if len(vals) < MIN_VALUES:
            reason = f"fewer_than_{MIN_VALUES}_values"
        elif Counter(vals).most_common(1)[0][1] >= 0.8 * len(vals):
            reason = "one_value_ge_80pct"
        else:
            reason = ""
        if (r["status"] == "kept") != (reason == "") or r["reason"] != reason:
            fail(f"{r['sample']}: exclusion decision {r['status']}/{r['reason']} != {reason!r}")
        if not reason:
            kept[r["sample"]] = vals
    with open(os.path.join(data_root, "filtered", DATASET_ID, "excluded_ids.tsv")) as fh:
        ex_rows = [l.rstrip("\n").split("\t") for l in fh][1:]
    if {a: int(b) for a, b in ex_rows} != dict(excluded):
        fail("excluded_ids.tsv disagrees with re-derivation")

    # ---- samples + index
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    files = sorted(f for f in os.listdir(sdir) if f.endswith(".bin"))
    if files != sorted(f"{n}.bin" for n in kept):
        fail("sample files do not match kept deployments")
    with open(os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")) as fh:
        index = [json.loads(l) for l in fh if l.strip()]
    if len(index) != len(kept):
        fail("index row count mismatch")
    hashes = set()
    total_bytes = 0
    for row in index:
        name = os.path.basename(row["sample_path"])[:-4]
        vals = kept.get(name)
        if vals is None:
            fail(f"index row for unknown sample {name}")
        want = b"".join(v.to_bytes(2, "little") for v in vals)
        with open(os.path.join(data_root, row["sample_path"]), "rb") as fh:
            got = fh.read()
        if got != want:
            fail(f"{name}: sample bytes differ from independent re-derivation")
        need = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint",
                "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(want), "value_count": len(vals),
                "min_value": min(vals), "max_value": max(vals), "zero_values": vals.count(0),
                "sample_path": f"samples/{DATASET_ID}/{SERIES_ID}/{name}.bin",
                "sha256": hashlib.sha256(want).hexdigest()}
        for k, v in need.items():
            if row.get(k) != v:
                fail(f"{name}: index {k}={row.get(k)!r} != {v!r}")
        if len(set(vals)) < 2:
            fail(f"{name}: constant sample")
        if row["sha256"] in hashes:
            fail(f"{name}: byte-identical to another sample")
        hashes.add(row["sha256"])
        total_bytes += len(want)

    counts = [len(v) for v in kept.values()]
    total_values = sum(counts)
    med = statistics.median(counts)
    if not (total_values >= 10000 or total_bytes >= 100000) or med < 1000:
        fail(f"below floor: values={total_values} bytes={total_bytes} median={med}")
    if len(kept) < 5:
        fail(f"only {len(kept)} samples")

    # ---- manifest
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    prim = [s for s in man["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != SERIES_ID:
        fail("manifest must declare exactly the one primary series")
    if prim[0]["sample_count"] != len(kept) or prim[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest counts {prim[0]['sample_count']}/{prim[0]['total_size_bytes']} "
             f"!= realized {len(kept)}/{total_bytes}")

    # ---- no MAC addresses in outputs
    for p in (tsv, os.path.join(data_root, "index", DATASET_ID, "samples.jsonl"),
              os.path.join(data_root, "filtered", DATASET_ID, "excluded_ids.tsv")):
        with open(p) as fh:
            if MAC_ANY.search(fh.read()):
                fail(f"MAC address found in {p}")

    print(f"verify ok: rows={n_rows} deployments={len(table)} samples={len(kept)} values={total_values} "
          f"bytes={total_bytes} median_values={med} min_values={min(counts)} max_values={max(counts)} "
          f"malformed_rows={n_malformed} quarantined_rows={sum(quarantined.values())} "
          f"sentinel_rows={sum(sentinel.values())} "
          f"excluded_id_rows={sum(excluded.values())} duplicates_dropped={sum(d[1] for d in derived.values())} "
          f"requantized={sum(d[2] for d in derived.values())}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    main(sys.argv[1], sys.argv[2])
