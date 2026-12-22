#!/usr/bin/env python3
"""Independent verification of the DE-1 SAI UV recipe output.

Re-derives every sample from the local range cache with its own minimal CDF
v2.6 walker (no code shared with cdf2.py / sai.py; gzip module instead of
zlib), applies the same frame policy, byte-compares the samples, recomputes
every index field, the ingest totals and the manifest totals, and rejects
degenerate, duplicate or out-of-policy frames.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import datetime
import gzip
import hashlib
import json
import re
import struct
import sys
import tomllib
from collections import Counter
from pathlib import Path

DATASET_ID = "spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8"
SERIES_ID = "de1_sai_uv_filter12_image_counts_u8"
SOURCES_SHA256 = "e57fd8da027bf4f353435835f0c0a59197aae046ae68c181599bbc7dfa255a5f"
BLOCK = 16384
W, H = 121, 150
N = W * H
MIN_DAYS = 250
MIN_YEARS = {1982, 1983, 1984, 1985, 1986, 1987, 1988}


class Fail(Exception):
    pass


# ------------------------------------------------------------ cached object
class Cached:
    def __init__(self, root: Path, size: int):
        self.size = size
        self.blocks: dict[int, bytes] = {}
        for p in root.glob("*.bin"):
            a, c = map(int, p.stem.split("_"))
            d = p.read_bytes()
            if len(d) != min((a + c) * BLOCK, size) - a * BLOCK:
                raise Fail(f"{p}: wrong run length")
            for i in range(c):
                if a + i in self.blocks:
                    raise Fail(f"{p}: overlapping block {a + i}")
                self.blocks[a + i] = d[i * BLOCK:(i + 1) * BLOCK]

    def get(self, off: int, n: int) -> bytes:
        if off < 0 or off + n > self.size:
            raise Fail(f"read {off}+{n} beyond object")
        out = b""
        while n > 0:
            b, o = divmod(off, BLOCK)
            if b not in self.blocks:
                raise Fail(f"block {b} not cached")
            piece = self.blocks[b][o:o + n]
            out += piece
            off += len(piece)
            n -= len(piece)
        return out


def i32(src: Cached, off: int, k: int = 1):
    v = struct.unpack(f">{k}i", src.get(off, 4 * k))
    return v[0] if k == 1 else v


def walk_cdf(src: Cached) -> dict:
    """Minimal v2 walk: global attribute strings and the zVDRs we need."""
    if src.get(0, 8) != bytes.fromhex("cdf260020000ffff"):
        raise Fail("not an uncompressed CDF v2.6")
    gdr = i32(src, 16)
    ver, rel, enc, flags = i32(src, 20, 4)
    if (ver, rel, enc, flags & 3) != (2, 6, 1, 2):
        raise Fail(f"CDR version/encoding/flags {ver}.{rel} {enc} {flags}")
    if i32(src, gdr + 4) != 2:
        raise Fail("GDR type")
    rhead, zhead, ahead, eof, nr = i32(src, gdr + 8, 5)
    if eof != src.size or nr != 0 or rhead != 0:
        raise Fail("GDR eof/rVariables")
    zvars = {}
    off = zhead
    while off:
        if i32(src, off + 4) != 8:
            raise Fail("zVDR type")
        nxt, dtype, maxrec, vxr = i32(src, off + 8, 4)
        vflags = i32(src, off + 28)
        srec = i32(src, off + 32)
        nelem = i32(src, off + 48)
        num = i32(src, off + 52)
        name = src.get(off + 64, 64).split(b"\0")[0].decode()
        nd = i32(src, off + 128)
        dims = list(i32(src, off + 132, nd)) if nd > 1 else ([i32(src, off + 132)] if nd == 1 else [])
        zvars[name] = {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "flags": vflags, "srec": srec,
                       "nelem": nelem, "num": num, "dims": dims}
        off = nxt
    gattrs = {}
    off = ahead
    while off:
        if i32(src, off + 4) != 4:
            raise Fail("ADR type")
        nxt, agr, scope = i32(src, off + 8, 3)
        name = src.get(off + 52, 64).split(b"\0")[0].decode()
        if scope in (1, 3):
            e = agr
            vals = []
            while e:
                enext, _an, dt, _num, ne = i32(src, e + 8, 5)
                raw = src.get(e + 48, ne) if dt in (51, 52) else b""
                vals.append(raw.split(b"\0")[0].decode("ascii", "replace"))
                e = enext
            gattrs[name] = vals
        off = nxt
    return {"zvars": zvars, "gattrs": gattrs}


def var_bytes(src: Cached, zv: dict) -> bytes:
    rec_bytes = {11: 1, 4: 4, 21: 4, 31: 8}[zv["dtype"]] * zv["nelem"]
    for d in zv["dims"]:
        rec_bytes *= d
    nrec = zv["maxrec"] + 1
    leaves = []

    def walk(off):
        while off:
            if i32(src, off + 4) != 6:
                raise Fail("VXR type")
            nxt, nent, nused = i32(src, off + 8, 3)
            fs = i32(src, off + 20, nent) if nent > 1 else (i32(src, off + 20),)
            ls = i32(src, off + 20 + 4 * nent, nent) if nent > 1 else (i32(src, off + 24),)
            os_ = i32(src, off + 20 + 8 * nent, nent) if nent > 1 else (i32(src, off + 28),)
            for k in range(nused):
                t = i32(src, os_[k] + 4)
                if t == 6:
                    walk(os_[k])
                else:
                    leaves.append((fs[k], ls[k], os_[k], t))
            off = nxt

    walk(zv["vxr"])
    leaves.sort()
    out = b""
    for first, last, off, t in leaves:
        if first != len(out) // rec_bytes:
            raise Fail("leaf coverage gap")
        size = i32(src, off)
        if t == 13:
            csize = i32(src, off + 12)
            if csize + 16 > size:
                raise Fail("CVVR size")
            part = gzip.decompress(src.get(off + 16, csize))
        elif t == 7:
            part = src.get(off + 8, (last - first + 1) * rec_bytes)
        else:
            raise Fail(f"leaf type {t}")
        if len(part) != (last - first + 1) * rec_bytes:
            raise Fail("leaf length")
        out += part
    if len(out) < nrec * rec_bytes:
        raise Fail("records missing")
    return out[:nrec * rec_bytes]


def ec_table() -> list[float]:
    t, v, step = [], 0, 1
    for c in range(128):
        t.append(float(v))
        if c >= 32 and (c - 32) % 16 == 0:
            step = 2 ** ((c - 32) // 16 + 1)
        v += step
    return t


def derive(src: Cached, date: str) -> tuple[list[dict], Counter]:
    cdf = walk_cdf(src)
    g = cdf["gattrs"]
    if g.get("Logical_file_id") != [f"DE_UV_SAI_{date}_V01"] or g.get("Source_name") != ["DE-1>Dynamics Explorer 1"] \
            or g.get("Descriptor") != ["SAI>Spin-Scan Auroral Imager"]:
        raise Fail(f"{date}: identity attributes")
    for k, v in g.items():
        if re.search(r"restrict|proprietary|licen[cs]e|rules[ _]of|all rights reserved", k + " " + " ".join(v), re.I):
            raise Fail(f"{date}: restrictive-looking global attribute {k}")
    z = cdf["zvars"]
    ic = z["Image_Counts"]
    if ic["dtype"] != 11 or ic["dims"] != [W, H] or ic["srec"] != 0:
        raise Fail(f"{date}: Image_Counts layout")
    nrec = ic["maxrec"] + 1
    if z["Filter"]["maxrec"] != ic["maxrec"] or z["Epoch"]["maxrec"] != ic["maxrec"]:
        raise Fail(f"{date}: per-record maxrec mismatch")
    ec = list(struct.unpack(">128f", var_bytes(src, z["ExpandedCount"])))
    if ec != ec_table():
        raise Fail(f"{date}: ExpandedCount table differs")
    filt = struct.unpack(f">{2 * nrec}i", var_bytes(src, z["Filter"]))
    ep = struct.unpack(f">{nrec}d", var_bytes(src, z["Epoch"]))
    img = var_bytes(src, ic)
    d0 = datetime.datetime(int(date[:4]), int(date[4:6]), int(date[6:]))
    out, seen, reasons = [], set(), Counter()
    for r in range(nrec):
        if (filt[2 * r], filt[2 * r + 1]) != (12, 1300):
            reasons["dropped_filter"] += 1
            continue
        if abs(ep[r]) >= 1e30:
            reasons["dropped_time"] += 1
            continue
        t = datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ep[r]) - datetime.timedelta(days=366)
        if not (d0 <= t < d0 + datetime.timedelta(days=1)):
            reasons["dropped_time"] += 1
            continue
        fr = img[r * N:(r + 1) * N]
        cnt = Counter(fr)
        if max(cnt) > 127:
            reasons["dropped_overflow"] += 1
            continue
        mv, mc = max(cnt.items(), key=lambda kv: (kv[1], -kv[0]))
        if mc / N >= 0.80 or len(cnt) < 16:
            reasons["dropped_flat"] += 1
            continue
        h = hashlib.sha256(fr).hexdigest()
        if h in seen:
            reasons["dropped_duplicate"] += 1
            continue
        seen.add(h)
        reasons["kept"] += 1
        out.append({"record": r, "bytes": fr, "sha256": h, "epoch": t, "max": max(cnt), "min": min(cnt),
                    "distinct_values": len(cnt), "mode_value": mv, "mode_fraction": round(mc / N, 6),
                    "zero_fraction": round(cnt.get(0, 0) / N, 6)})
    reasons["source_records"] += nrec
    return out, reasons


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    raw = (recipe_dir / "sources.tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        raise Fail("sources.tsv changed")
    rows_src = [ln.split("\t") for ln in raw.decode().splitlines()[1:]]
    index = [json.loads(x) for x in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise Fail("duplicate sample_path in index")
    expect_paths = set()
    totals = Counter()
    pooled = Counter()
    hashes = set()
    days, years = set(), set()
    for date, key, size, _etag, _lm in rows_src:
        stem = key.rsplit("/", 1)[1][:-4]
        src = Cached(data_root / "downloads" / DATASET_ID / "ranges" / stem, int(size))
        frames, reasons = derive(src, date)
        totals.update(reasons)
        for fr in frames:
            hms = fr["epoch"].strftime("%H%M%S")
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{date[:4]}/de1_sai_uv_{date}_{hms}_r{fr['record']:03d}.bin"
            if rel in expect_paths:
                raise Fail(f"path collision {rel}")
            expect_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                raise Fail(f"missing index row {rel}")
            data = (data_root / rel).read_bytes()
            if data != fr["bytes"]:
                raise Fail(f"{rel}: bytes differ from independent decode")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                    "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": N, "value_count": N,
                    "sample_shape": [H, W], "date": date, "source_key": key, "record": fr["record"],
                    "sha256": fr["sha256"], "filter_number": 12, "filter_wavelength_angstrom": 1300,
                    "epoch_utc": fr["epoch"].strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"}
            for k in ("min", "max", "distinct_values", "mode_value", "mode_fraction", "zero_fraction"):
                want[k] = fr[k]
            for k, v in want.items():
                if row.get(k) != v:
                    raise Fail(f"{rel}: index {k}={row.get(k)!r}, recomputed {v!r}")
            if fr["sha256"] in hashes:
                raise Fail(f"{rel}: duplicate frame across days")
            hashes.add(fr["sha256"])
            pooled.update(data)
            days.add(date)
            years.add(int(date[:4]))
    if expect_paths != set(by_path):
        raise Fail(f"index has {len(set(by_path) - expect_paths)} unexpected rows")
    on_disk = {str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file()}
    if on_disk != expect_paths:
        raise Fail(f"sample tree has {len(on_disk - expect_paths)} extra / {len(expect_paths - on_disk)} missing files")
    n = len(index)
    total_bytes = n * N
    mode_v, mode_c = pooled.most_common(1)[0]
    if mode_c / total_bytes >= 0.80:
        raise Fail(f"pooled code {mode_v} covers {mode_c / total_bytes:.3f} of output")
    if len(days) < MIN_DAYS or not MIN_YEARS <= years:
        raise Fail(f"scope: {len(days)} days, years {sorted(years)}")
    stats = json.loads((data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    for k in ("source_records", "dropped_filter", "dropped_time", "dropped_overflow", "dropped_flat",
              "dropped_duplicate", "kept"):
        if stats["totals"].get(k, 0) != totals.get(k, 0):
            raise Fail(f"ingest_stats {k}={stats['totals'].get(k)} recomputed {totals.get(k, 0)}")
    if stats["samples"] != n or stats["bytes"] != total_bytes:
        raise Fail("ingest_stats sample/bytes totals")
    man = tomllib.loads((recipe_dir / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s.get("role") == "primary"]
    if len(ser) != 1 or ser[0]["id"] != SERIES_ID:
        raise Fail("manifest primary series")
    if ser[0]["sample_count"] != n or ser[0]["total_size_bytes"] != total_bytes:
        raise Fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} != realized {n}/{total_bytes}")
    print(f"verify ok: {n} samples, {total_bytes} bytes, {len(days)} days, years {min(years)}-{max(years)}, "
          f"pooled mode {mode_v} share {mode_c / total_bytes:.3f}, totals {dict(totals)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Fail as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}") from None
