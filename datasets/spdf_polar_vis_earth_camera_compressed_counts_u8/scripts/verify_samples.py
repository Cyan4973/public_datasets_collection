#!/usr/bin/env python3
"""Independent verifier for spdf_polar_vis_earth_camera_compressed_counts_u8.

It does not import cdfrange.py or polar_vis.py. It walks each pinned CDF with
its own minimal parser (GDR -> zVDR chain by name, recursive VXR traversal,
gzip.decompress of CVVRs or plain VVRs, big-endian NETWORK values), checks
Sensor == 0 and the ExpandedCount quasi-log table, re-applies the frame policy (Filter number 0, D_Qual == 0, at
most 2,048 pixels at 255, mode share < 0.80 and >= 32 distinct codes) and
the per-day thinning (at most 160 evenly spaced candidates), then
byte-compares every sample and every index field. It rejects constant,
degenerate and duplicate samples, requires all 12 years 1996-2007, checks that
no code holds >= 80% of the pooled output, re-checks the ingest totals and
the manifest totals.

Usage: verify_samples.py RECIPE_DIR DATA_ROOT
"""
from __future__ import annotations

import datetime
import gzip
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "spdf_polar_vis_earth_camera_compressed_counts_u8"
SERIES_ID = "polar_vis_earth_camera_uv_image_counts_u8"
SOURCES_SHA256 = "40d77d422c689eb19e83fd900876f791ec5994431e1855b7d21197a1f7a1bbbd"
FRAME = 256 * 256
YEARS = {str(y) for y in range(1996, 2008)}


class Mini:
    """Minimal independent CDF v3 zVariable reader (whole file in memory)."""

    def __init__(self, b: bytes):
        self.b = b
        if b[:8] != bytes.fromhex("cdf300010000ffff"):
            raise ValueError("not an uncompressed CDF v3 file")
        gdr = struct.unpack_from(">q", b, 8 + 12)[0]
        enc, flags = struct.unpack_from(">ii", b, 8 + 12 + 8 + 8)
        if enc != 1 or (flags & 1):
            raise ValueError(f"encoding {enc} / flags {flags}: need NETWORK column-major")
        if struct.unpack_from(">i", b, gdr + 8)[0] != 2:
            raise ValueError("GDR record type mismatch")
        self.zhead = struct.unpack_from(">q", b, gdr + 12 + 8)[0]

    def zvar(self, name: str) -> dict:
        off, seen = self.zhead, set()
        while off and off not in seen:
            seen.add(off)
            b = self.b
            if struct.unpack_from(">i", b, off + 8)[0] != 8:
                raise ValueError("zVDR type mismatch")
            nxt, dtype, maxrec, vxr = struct.unpack_from(">qiiq", b, off + 12)
            flags = struct.unpack_from(">i", b, off + 12 + 8 + 4 + 4 + 8 + 8)[0]
            nm = b[off + 84:off + 84 + 256].split(b"\0", 1)[0].decode()
            if nm == name:
                nd = struct.unpack_from(">i", b, off + 340)[0]
                dims = list(struct.unpack_from(f">{nd}i", b, off + 344))
                return {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "recvary": bool(flags & 1), "dims": dims}
            off = nxt
        raise ValueError(f"zVariable {name} not found")

    def read(self, name: str, rec_bytes: int) -> bytes:
        v = self.zvar(name)
        leaves = []

        def walk(off: int, depth: int) -> None:
            if depth > 16:
                raise ValueError("VXR depth")
            while off:
                b = self.b
                if struct.unpack_from(">i", b, off + 8)[0] != 6:
                    raise ValueError("expected VXR")
                nxt, n, used = struct.unpack_from(">qii", b, off + 12)
                base = off + 12 + 16
                for k in range(used):
                    first = struct.unpack_from(">i", b, base + 4 * k)[0]
                    last = struct.unpack_from(">i", b, base + 4 * n + 4 * k)[0]
                    child = struct.unpack_from(">q", b, base + 8 * n + 8 * k)[0]
                    rs, rt = struct.unpack_from(">qi", b, child)
                    if rt == 6:
                        walk(child, depth + 1)
                    elif rt == 7:
                        leaves.append((first, last, b[child + 12:child + 12 + (last - first + 1) * rec_bytes]))
                    elif rt == 13:
                        csize = struct.unpack_from(">q", b, child + 16)[0]
                        try:
                            payload = gzip.decompress(b[child + 24:child + 24 + csize])
                        except (OSError, EOFError, zlib.error) as exc:
                            raise ValueError(f"{name}: CVVR at {child} does not inflate: {exc}") from None
                        leaves.append((first, last, payload))
                    else:
                        raise ValueError(f"leaf type {rt}")
                off = nxt

        walk(v["vxr"], 0)
        leaves.sort(key=lambda x: x[0])
        out, expect = bytearray(), 0
        n = v["maxrec"] + 1
        for first, last, payload in leaves:
            if first != expect or len(payload) != (last - first + 1) * rec_bytes:
                raise ValueError(f"{name}: leaf coverage/size mismatch at {first}")
            out += payload
            expect = last + 1
        if expect < n:
            raise ValueError(f"{name}: leaves cover {expect} < {n} records")
        return bytes(out[:n * rec_bytes])


def hist_of(f: bytes) -> list[int]:
    return [f.count(bytes([v])) for v in range(256)]


def derive(path: Path, date: str) -> tuple[list[tuple[int, bytes, dict]], dict]:
    m = Mini(path.read_bytes())
    iv = m.zvar("Image_Counts")
    if iv["dtype"] != 11 or iv["dims"] != [256, 256] or not iv["recvary"]:
        raise ValueError(f"{path.name}: Image_Counts not CDF_UINT1 [256,256]")
    sv = m.zvar("Sensor")
    if sv["recvary"] or m.read("Sensor", 1) != b"\x00":
        raise ValueError(f"{path.name}: Sensor is not a constant 0")
    ev = m.zvar("ExpandedCount")
    table = [float(c) if c < 64 else 64 * 2 ** ((c - 64) // 32) + ((c - 64) % 32) * 2 ** ((c - 64) // 32 + 1)
             + (2 ** ((c - 64) // 32 + 1) - 1) / 2 for c in range(256)]
    if ev["dtype"] != 21 or ev["recvary"] or list(struct.unpack(">256f", m.read("ExpandedCount", 1024))) != table:
        raise ValueError(f"{path.name}: ExpandedCount is not the pinned quasi-log table")
    n = iv["maxrec"] + 1
    for name, dt, rb in (("Epoch", 31, 8), ("D_Qual", 4, 4), ("Filter", 4, 8), ("Int_Time_Half", 22, 8)):
        v = m.zvar(name)
        if v["dtype"] != dt or v["maxrec"] != iv["maxrec"]:
            raise ValueError(f"{path.name}: {name} inconsistent")
    data = m.read("Image_Counts", FRAME)
    ep = struct.unpack(f">{n}d", m.read("Epoch", 8))
    dq = struct.unpack(f">{n}i", m.read("D_Qual", 4))
    fl = struct.unpack(f">{2 * n}i", m.read("Filter", 8))
    ih = struct.unpack(f">{n}d", m.read("Int_Time_Half", 8))
    st = {"source_records": n, "dropped_filter": 0, "dropped_quality": 0, "dropped_fill_block": 0,
          "dropped_flat": 0}
    cands = []
    day0 = datetime.datetime.strptime(date, "%Y%m%d")
    for r in range(n):
        if fl[2 * r] != 0:
            st["dropped_filter"] += 1
            continue
        if dq[r] != 0:
            st["dropped_quality"] += 1
            continue
        f = data[r * FRAME:(r + 1) * FRAME]
        h = hist_of(f)
        if h[255] > 2048:
            st["dropped_fill_block"] += 1
            continue
        mode = max(range(256), key=lambda v: (h[v], -v))
        distinct = sum(1 for x in h if x)
        if h[mode] / FRAME >= 0.80 or distinct < 32:
            st["dropped_flat"] += 1
            continue
        t = datetime.datetime(1, 1, 1) + datetime.timedelta(milliseconds=ep[r] - 366 * 86400000)
        if not day0 <= t < day0 + datetime.timedelta(days=1):
            raise ValueError(f"{path.name}: record {r} outside the file day")
        nz = [v for v in range(256) if h[v]]
        cands.append((r, f, {"epoch_utc": t.strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                             "int_time_half_ms": ih[r], "filter_wavelength_angstrom": fl[2 * r + 1],
                             "distinct_values": distinct, "min": nz[0], "max": nz[-1], "mode_value": mode,
                             "mode_fraction": round(h[mode] / FRAME, 6), "count_255": h[255]}))
    k = len(cands)
    pick = range(k) if k <= 160 else [((2 * j + 1) * k) // 320 for j in range(160)]
    chosen = [cands[i] for i in pick]
    st["candidates"] = k
    st["selected"] = len(chosen)
    return chosen, st


def main() -> int:
    recipe, root = Path(sys.argv[1]), Path(sys.argv[2])
    raw = (recipe / "sources.tsv").read_bytes()
    if hashlib.sha256(raw).hexdigest() != SOURCES_SHA256:
        raise SystemExit("sources.tsv checksum mismatch")
    srcs = [ln.split("\t") for ln in raw.decode().splitlines()[1:]]
    index = [json.loads(x) for x in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise SystemExit("duplicate sample_path in index")
    stats = json.loads((root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    hashes, seen, years, totals = set(), set(), {}, {}
    pooled = [0] * 256
    for year, date, key, *_ in srcs:
        name = key.rsplit("/", 1)[1]
        chosen, st = derive(root / "downloads" / DATASET_ID / "cdf" / name, date)
        for k_, v_ in st.items():
            totals[k_] = totals.get(k_, 0) + v_
        for r, f, fm in chosen:
            rel = (f"samples/{DATASET_ID}/{SERIES_ID}/{year}/po_vis_earth_{date}_"
                   f"{fm['epoch_utc'][11:19].replace(':', '')}_r{r:04d}.bin")
            row = by_path.get(rel)
            if row is None:
                raise SystemExit(f"{rel}: expected sample missing from index")
            got = (root / rel).read_bytes()
            if got != f:
                raise SystemExit(f"{rel}: bytes differ from independent re-derivation")
            want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
                    "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": FRAME,
                    "value_count": FRAME, "sample_shape": [256, 256], "sample_axes": ["image_row", "image_column"],
                    "year": int(year), "date": date, "source_key": key, "source_variable": "Image_Counts",
                    "record": r, "sha256": hashlib.sha256(got).hexdigest(), **fm}
            for k_, v_ in want.items():
                if row.get(k_) != v_:
                    raise SystemExit(f"{rel}: index field {k_} = {row.get(k_)!r}, expected {v_!r}")
            if fm["distinct_values"] < 32 or fm["mode_fraction"] >= 0.80 or fm["min"] == fm["max"]:
                raise SystemExit(f"{rel}: degenerate frame")
            if row["sha256"] in hashes:
                raise SystemExit(f"{rel}: duplicate sample")
            hashes.add(row["sha256"])
            seen.add(rel)
            years[year] = years.get(year, 0) + 1
            for v in range(256):
                pooled[v] += got.count(bytes([v]))
        print(f"ok {name}: {st}")
    if seen != set(by_path):
        raise SystemExit(f"index has unexpected rows: {sorted(set(by_path) - seen)[:3]}")
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*.bin")}
    if on_disk != seen:
        raise SystemExit(f"sample files on disk differ from index ({len(on_disk)} vs {len(seen)})")
    if set(years) != YEARS:
        raise SystemExit(f"years present {sorted(years)} != 1996..2007")
    if totals != stats["totals"]:
        raise SystemExit(f"ingest_stats totals {stats['totals']} != recomputed {totals}")
    tot = sum(pooled)
    top = max(range(256), key=lambda v: pooled[v])
    if pooled[top] / tot >= 0.80:
        raise SystemExit(f"pooled output dominated by code {top} ({pooled[top] / tot:.3f})")
    man = tomllib.loads((recipe / "manifest.toml").read_text())
    ser = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if (ser["sample_count"], ser["total_size_bytes"]) != (len(seen), len(seen) * FRAME):
        raise SystemExit(f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']}"
                         f" != realized {len(seen)}/{len(seen) * FRAME}")
    print(f"verify ok: {len(seen)} samples, {len(seen) * FRAME} bytes, per year {dict(sorted(years.items()))}, "
          f"pooled top code {top} share {pooled[top] / tot:.4f}, totals {totals}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
