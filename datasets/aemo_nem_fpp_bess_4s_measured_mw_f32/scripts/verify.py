#!/usr/bin/env python3
"""Independent verification of aemo_nem_fpp_bess_4s_measured_mw_f32.

Re-derives every sample with a separate decode path: zlib inflates the outer
member into a temporary daily zip on disk, stdlib zipfile opens the CSV inside
it, csv.reader parses the rows (header-keyed), datetime places them in 4 s
slots, and array('f') packs float32. Applies the same drop policy as build.py
(missing slot, blank/non-finite value, conflicting duplicate, quality flag not
in {1, 2}, one value >= 80 % of the trace) and byte-compares each sample. Also
checks index fields against the files and manifest, finiteness, the physical
MW domain, per-trace and per-sample non-degeneracy, chronological coverage
and manifest totals.
"""
from __future__ import annotations

import argparse
import array
import collections
import csv
import datetime as dt
import hashlib
import io
import json
import math
import os
import struct
import sys
import tomllib
import zipfile
import zlib

DATASET_ID = "aemo_nem_fpp_bess_4s_measured_mw_f32"
SERIES_ID = "bess_measured_mw_f32"
SLOTS = 10800
MW_ABS_MAX = 2000.0


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def inflate_outer(entry_path, member, tmp_path):
    with open(entry_path, "rb") as fh, open(tmp_path, "wb") as out:
        head = fh.read(30)
        sig, _v, flag, method, _t, _d, _c, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", head)
        name = fh.read(nl).decode()
        fh.read(el)
        if sig != 0x04034B50 or name != member or method != 8:
            fail(f"{entry_path}: bad outer local header ({name})")
        d = zlib.decompressobj(-15)
        crc = 0
        while True:
            buf = fh.read(1 << 20)
            if not buf:
                break
            o = d.decompress(buf)
            crc = zlib.crc32(o, crc)
            out.write(o)
        o = d.flush()
        crc = zlib.crc32(o, crc)
        out.write(o)
        if not d.eof or d.unused_data:
            fail(f"{entry_path}: outer deflate stream not cleanly terminated")
    return crc


def rederive(tmp_zip, file_date, half, bess):
    day = dt.datetime.strptime(file_date, "%Y%m%d") - dt.timedelta(days=1)
    w0 = day + dt.timedelta(hours=4 if half == "h1" else 16, seconds=4)
    with zipfile.ZipFile(tmp_zip) as z:
        names = [n for n in z.namelist() if n.upper().endswith(".CSV")]
        if len(names) != 1:
            fail(f"daily zip holds {names}")
        traces = {}
        tcache = {}
        with z.open(names[0]) as raw:
            rdr = csv.reader(io.TextIOWrapper(raw, encoding="ascii", newline=""))
            cols = None
            for rec in rdr:
                if not rec:
                    continue
                if rec[0] == "I" and rec[1] == "FPP" and rec[2] == "UNIT_MW":
                    cols = {c: k for k, c in enumerate(rec)}
                    cu, ct, cv, cm, cq = (cols["FPP_UNITID"], cols["MEASUREMENT_DATETIME"], cols["VERSIONNO"],
                                          cols["MEASURED_MW"], cols["MW_QUALITY_FLAG"])
                    continue
                if rec[0] != "D" or rec[1] != "FPP" or rec[2] != "UNIT_MW":
                    continue
                u = rec[cu]
                if u not in bess:
                    continue
                ts = rec[ct]
                slot = tcache.get(ts, -2)
                if slot == -2:
                    t = dt.datetime.strptime(ts, "%Y/%m/%d %H:%M:%S")
                    delta = int((t - w0).total_seconds())
                    slot = delta // 4 if delta % 4 == 0 and 0 <= delta < SLOTS * 4 else -1
                    tcache[ts] = slot
                if slot < 0:
                    continue
                tr = traces.setdefault(u, {})
                ver = int(rec[cv])
                prev = tr.get(slot)
                cur = (ver, rec[cm], rec[cq])
                if prev is None or ver > prev[0]:
                    tr[slot] = cur
                elif ver == prev[0] and cur != prev:
                    tr.setdefault("conflict", True)
    kept = []
    for u in sorted(traces):
        tr = traces[u]
        if tr.get("conflict") or any(s not in tr for s in range(SLOTS)):
            continue
        if any(tr[s][2] not in ("1", "2") for s in range(SLOTS)):
            continue
        try:
            nums = [float(tr[s][1]) for s in range(SLOTS)]
        except ValueError:
            continue
        if not all(math.isfinite(x) for x in nums):
            continue
        a = array.array("f", nums)
        if sys.byteorder != "little":
            a.byteswap()
        b = a.tobytes()
        top = collections.Counter(b[i:i + 4] for i in range(0, len(b), 4)).most_common(1)[0][1]
        if top >= 0.8 * SLOTS:
            continue
        kept.append((u, b))
    return kept, w0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe-dir", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    data = a.data_root
    with open(os.path.join(a.recipe_dir, "manifest.toml"), "rb") as fh:
        man = tomllib.load(fh)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    with open(os.path.join(a.recipe_dir, "scripts", "bess_duids.txt")) as fh:
        bess = {ln.strip() for ln in fh if ln.strip() and not ln.startswith("#")}
    members = []
    with open(os.path.join(a.recipe_dir, "scripts", "members.tsv")) as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            members.append((f[0], f[1], f[4], int(f[7], 16)))
    members.sort()
    idx_path = os.path.join(data, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(ln) for ln in open(idx_path)]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path in index")
    sample_dir = os.path.join(data, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sample_dir) if f.endswith(".bin"))
    if sorted(os.path.basename(p) for p in by_path) != on_disk:
        fail("index rows and sample files disagree")
    tmp_dir = os.path.join(data, "extracted", DATASET_ID)
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_zip = os.path.join(tmp_dir, "_verify_daily.zip")

    seen = 0
    tot_v = 0
    for file_date, half, member, crc in members:
        entry = os.path.join(data, "downloads", DATASET_ID, "members", member[:-4] + ".zipentry")
        if inflate_outer(entry, member, tmp_zip) != crc:
            fail(f"{member}: daily zip CRC mismatch")
        kept, w0 = rederive(tmp_zip, file_date, half, bess)
        os.remove(tmp_zip)
        td = (dt.datetime.strptime(file_date, "%Y%m%d") - dt.timedelta(days=1)).strftime("%Y%m%d")
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, f"{td}_{half}.bin")
        if not kept:
            if rel in by_path:
                fail(f"{rel}: index has a sample the re-derivation drops entirely")
            print(f"{td} {half}: no surviving traces (no sample expected)")
            continue
        r = by_path.get(rel)
        if r is None:
            fail(f"{rel}: re-derivation yields {len(kept)} traces but no sample was built")
        expect = b"".join(k[1] for k in kept)
        with open(os.path.join(data, rel), "rb") as fh:
            got = fh.read()
        if got != expect:
            fail(f"{rel}: bytes differ from independent re-derivation")
        if r["units"] != [k[0] for k in kept]:
            fail(f"{rel}: unit list differs")
        n = len(got) // 4
        vals = struct.unpack(f"<{n}f", got)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float", "bit_width": 32,
            "float_format": "ieee754", "endianness": "little", "element_size_bytes": 4,
            "sample_size_bytes": len(got), "value_count": n, "unit_count": len(kept),
            "values_per_unit": SLOTS, "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(got).hexdigest(),
            "window_start": w0.strftime("%Y-%m-%dT%H:%M:%S+10:00"),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{rel}: index {k}={r.get(k)!r} expected {v!r}")
        if n != SLOTS * len(kept) or n < 1000:
            fail(f"{rel}: value count {n}")
        if not all(math.isfinite(x) and abs(x) <= MW_ABS_MAX for x in vals):
            fail(f"{rel}: non-finite or out-of-domain MW")
        top = collections.Counter(got[i:i + 4] for i in range(0, len(got), 4)).most_common(1)[0][1]
        if top >= 0.8 * n:
            fail(f"{rel}: one value fills {top / n:.1%} of the sample")
        if len(set(vals)) < 100:
            fail(f"{rel}: degenerate ({len(set(vals))} distinct values)")
        if not set(r["units"]) <= bess:
            fail(f"{rel}: unit outside the pinned BESS list")
        seen += 1
        tot_v += n
        print(f"{td} {half}: ok units={len(kept)} values={n} min={min(vals):g} max={max(vals):g}", flush=True)
    if seen != len(rows):
        fail(f"verified {seen} samples but index has {len(rows)}")
    if ser["sample_count"] != seen or ser["total_size_bytes"] != 4 * tot_v:
        fail(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} "
             f"!= realized {seen}/{4 * tot_v}")
    print(f"verify ok samples={seen} values={tot_v} bytes={4 * tot_v}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
