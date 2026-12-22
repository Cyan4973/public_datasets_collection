#!/usr/bin/env python3
"""Independently verify the S-BIAD2088 JPK QI vDeflection samples.

usage: verify_samples.py RECIPE_DIR DATA_ROOT

Independent of build_samples.py: own gzip/tar walk over the local prefix,
and a sequential ZIP local-header parser (data descriptors, CRC-32 and size
checks) instead of zipfile's central directory. It re-applies the same map
and pixel policy, re-derives every sample byte-for-byte, and checks the
index, the manifest totals and non-degeneracy.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "bia_sbiad2088_jpk_qi_afm_vdeflection_i32"
SERIES_ID = "jpk_qi_vdeflection_i32"
PREFIX_NAME = "AFM.tar.gz.prefix"
MAX_SKIPPED_PIXEL_FRACTION = 0.01
MIN_DISTINCT_VALUES = 1000
MAX_MAPS = int(os.environ.get("JPKQI_SELFTEST_MAX_MAPS", "40"))
MAX_PRIMARY_BYTES = 950_000_000
MIN_MAPS = int(os.environ.get("JPKQI_SELFTEST_MIN_MAPS", "5"))
INDEX_KEYS = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
              "element_size_bytes", "sample_size_bytes", "value_count")

SEG_RE = re.compile(r"^index/(\d+)/segments/(\d+)/(segment-header\.properties|channels/vDeflection\.dat)$")
PIX_RE = re.compile(r"^index/(\d+)/header\.properties$")


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAILED: {msg}")


KEEP_KEYS = {
    "quantitative-imaging-series.force-segments.count", "channels.list", "channel.vDeflection.lcd-info.*",
    "force-segment-header.num-points", "channel.vDeflection.data.num-points",
    "channel.vDeflection.data.file.format", "channel.vDeflection.data.file.name",
}


def small_props(raw: bytes) -> dict[str, str]:
    return {k: v for k, v in props(raw).items() if k in KEEP_KEYS}


def props(raw: bytes) -> dict[str, str]:
    out = {}
    for line in raw.decode("utf-8", "replace").splitlines():
        s = line.strip()
        if s and s[0] not in "#!" and "=" in s:
            k, v = s.split("=", 1)
            out[k.strip().replace("\\:", ":")] = v.strip().replace("\\:", ":").replace("\\=", "=")
    return out


def gunzip_chunks(path: Path):
    d = zlib.decompressobj(31)
    with path.open("rb") as fh:
        while chunk := fh.read(4 << 20):
            while chunk:
                yield d.decompress(chunk)
                if d.eof and d.unused_data:
                    chunk = d.unused_data
                    d = zlib.decompressobj(31)
                else:
                    chunk = b""


class Stream:
    def __init__(self, path: Path) -> None:
        self.it = gunzip_chunks(path)
        self.buf = bytearray()
        self.done = False

    def take(self, n: int) -> bytes:
        while len(self.buf) < n and not self.done:
            try:
                self.buf += next(self.it)
            except StopIteration:
                self.done = True
        out = bytes(self.buf[:n])
        del self.buf[:n]
        return out


def tar_members(path: Path):
    """Yield (name, typeflag, size, payload_or_None). payload only for .jpk-qi-data."""
    s = Stream(path)
    pending_long = None
    while True:
        h = s.take(512)
        if len(h) < 512 or h == bytes(512):
            return
        if int(h[148:156].split(b"\0")[0].strip() or b"0", 8) != sum(h) - sum(h[148:156]) + 256:
            fail("tar header checksum")
        name = h[:100].split(b"\0")[0].decode("utf-8", "replace")
        size = int(h[124:136].split(b"\0")[0].strip() or b"0", 8)
        tf = chr(h[156]) if h[156] else "0"
        padded = size + (-size) % 512
        if tf in "Lxg":
            body = s.take(padded)
            if len(body) < padded:
                return
            if tf == "L":
                pending_long = body[:size].split(b"\0")[0].decode("utf-8", "replace")
            continue
        if pending_long:
            name, pending_long = pending_long, None
        name = name.replace("\\", "/")
        while name.startswith("./"):
            name = name[2:]
        want = tf in "07" and name.endswith(".jpk-qi-data")
        if want:
            body = s.take(size)
            if len(body) < size:
                yield name, tf, size, None  # truncated by the prefix
                return
            yield name, tf, size, body
            pad = padded - size
            if len(s.take(pad)) < pad:
                return
        else:
            got = 0
            while got < padded:
                piece = s.take(min(8 << 20, padded - got))
                if not piece:
                    break
                got += len(piece)
            if got < size:
                yield name, tf, size, None
                return
            yield name, tf, size, b""


def zip_entries(mem: bytes):
    """Sequential local-header walk with CRC/size checks; yields (name, data)."""
    mv = memoryview(mem)
    p = 0
    while True:
        sig = mem[p:p + 4]
        if sig == b"PK\x01\x02" or sig == b"PK\x06\x06" or sig == b"PK\x05\x06":
            return
        if sig != b"PK\x03\x04":
            fail(f"zip: unexpected signature {sig!r} at {p}")
        _, flag, method, _, _, crc, csize, usize, nlen, elen = struct.unpack_from("<HHHHHIIIHH", mem, p + 4)
        name = mem[p + 30:p + 30 + nlen].decode("utf-8", "replace")
        extra = mem[p + 30 + nlen:p + 30 + nlen + elen]
        zip64 = False
        q = 0
        while q + 4 <= len(extra):
            hid, hlen = struct.unpack_from("<HH", extra, q)
            if hid == 1:
                zip64 = True
            q += 4 + hlen
        start = p + 30 + nlen + elen
        if method == 8:
            window = 16384
            while True:
                d = zlib.decompressobj(-15)
                data = d.decompress(mv[start:start + window])
                if d.eof or start + window >= len(mem):
                    break
                window *= 4
            if not d.eof:
                fail(f"zip: deflate stream of {name} truncated")
            used = min(window, len(mem) - start) - len(d.unused_data)
        elif method == 0 and not flag & 8:
            data = bytes(mv[start:start + csize])
            used = csize
        else:
            fail(f"zip: unsupported method/flag {method}/{flag} for {name}")
        p = start + used
        if flag & 8:
            if mem[p:p + 4] == b"PK\x07\x08":
                p += 4
            if zip64:
                crc, csize, usize = struct.unpack_from("<IQQ", mem, p)
                p += 20
            else:
                crc, csize, usize = struct.unpack_from("<III", mem, p)
                p += 12
        if csize != used or usize != len(data) or zlib.crc32(data) != crc:
            fail(f"zip: size/CRC mismatch for {name}")
        yield name, data


def decode_map(mem: bytes):
    seg_hdr: dict[tuple[int, int], dict] = {}
    seg_dat: dict[tuple[int, int], bytes] = {}
    pix_hdr: dict[int, dict] = {}
    shared = top = None
    for name, data in zip_entries(mem):
        m = SEG_RE.match(name)
        if m:
            key = (int(m.group(1)), int(m.group(2)))
            if m.group(3).startswith("segment"):
                seg_hdr[key] = small_props(data)
            else:
                seg_dat[key] = data
            continue
        m = PIX_RE.match(name)
        if m:
            pix_hdr[int(m.group(1))] = small_props(data)
        elif name == "shared-data/header.properties":
            shared = props(data)
        elif name == "header.properties":
            top = props(data)
    if shared is None or top is None or not pix_hdr:
        return None, "missing_headers"
    if not top.get("type", "").startswith("quantitative-imaging-map"):
        return None, "top_type"
    ne = top.get("quantitative-imaging-map.settings.force-settings.extend.num-points", "")
    nr = top.get("quantitative-imaging-map.settings.force-settings.retract.num-points", "")
    if not ne.isdigit() or ne != nr or int(ne) <= 0:
        return None, "nominal_points"
    nominal = int(ne)
    n = max(pix_hdr) + 1
    out = array("i")
    lcd_ref = None
    kept = skipped = ext_total = ext_short = 0
    for i in range(n):
        ph = pix_hdr.get(i)
        if ph is None or ph.get("quantitative-imaging-series.force-segments.count") != "2":
            skipped += 1
            continue
        curve = array("i")
        ok = True
        for seg in (0, 1):
            sh = seg_hdr.get((i, seg))
            if sh is None or "vDeflection" not in sh.get("channels.list", "").split() \
                    or sh.get("channel.vDeflection.lcd-info.*") is None:
                ok = False
                break
            lcd = sh["channel.vDeflection.lcd-info.*"]
            lcd_ref = lcd_ref or lcd
            if lcd != lcd_ref:
                return None, "lcd_inconsistent"
            np_s = sh.get("force-segment-header.num-points", "")
            if not np_s.isdigit() or np_s != sh.get("channel.vDeflection.data.num-points"):
                ok = False
                break
            npts = int(np_s)
            if (seg == 1 and npts != nominal) or (seg == 0 and not 0 < npts <= nominal):
                ok = False
                break
            if sh.get("channel.vDeflection.data.file.format") != "raw":
                return None, "format_not_raw"
            if sh.get("channel.vDeflection.data.file.name") != "channels/vDeflection.dat":
                ok = False
                break
            raw = seg_dat.get((i, seg))
            if raw is None or len(raw) != 4 * npts:
                ok = False
                break
            curve.extend(struct.unpack(f">{npts}i", raw))
            if seg == 0:
                ext_len = npts
        if not ok:
            skipped += 1
            continue
        out.extend(curve)
        kept += 1
        ext_total += ext_len
        ext_short += ext_len < nominal
    if lcd_ref is None:
        return None, "no_segments"
    pre = f"lcd-info.{lcd_ref}."
    if shared.get(pre + "channel.name") != "vDeflection" or shared.get(pre + "type") != "integer-data" \
            or shared.get(pre + "encoder.type") != "signedinteger":
        return None, "lcd_type_or_encoder"
    encoder = {k[len(pre):]: v for k, v in sorted(shared.items()) if k.startswith(pre + "encoder.")}
    return {"values": out, "n": n, "kept": kept, "skipped": skipped, "encoder": encoder,
            "nominal": nominal, "ext_total": ext_total, "ext_short": ext_short}, None


def main() -> int:
    recipe_dir, data_root = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series = {s["id"]: s for s in manifest["series"]}
    if set(series) != {SERIES_ID}:
        fail(f"unexpected manifest series {sorted(series)}")
    prefix = data_root / "downloads" / DATASET_ID / PREFIX_NAME
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if not rows:
        fail("empty index")
    for r in rows:
        for k in INDEX_KEYS:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, SERIES_ID, "int", 32, "little", 4):
            fail(f"index row metadata {r['sample_path']}")
    sample_files = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).iterdir())
    if sample_files != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory and index disagree")

    expected = []
    ref_encoder = None
    total = 0
    for name, tf, size, body in tar_members(prefix):
        if not name.endswith(".jpk-qi-data") or tf not in "07":
            continue
        if len(expected) >= MAX_MAPS or body is None:
            break
        info, why = decode_map(body)
        del body
        if info is None:
            print(f"policy drop {name}: {why}")
            continue
        if info["skipped"] > MAX_SKIPPED_PIXEL_FRACTION * info["n"]:
            print(f"policy drop {name}: incomplete pixels {info['skipped']}")
            continue
        ref_encoder = ref_encoder or info["encoder"]
        if info["encoder"] != ref_encoder:
            print(f"policy drop {name}: encoder differs")
            continue
        vals = info["values"]
        if len(set(vals)) < MIN_DISTINCT_VALUES:
            print(f"policy drop {name}: degenerate")
            continue
        if total + 4 * len(vals) > MAX_PRIMARY_BYTES:
            break
        total += 4 * len(vals)
        if sys.byteorder != "little":
            vals.byteswap()
        le = vals.tobytes()
        expected.append((name, size, info, hashlib.sha256(le).hexdigest(), len(vals), min(vals), max(vals)))
        print(f"re-derived {name}: pixels {info['kept']}/{info['n']} values {len(vals)}")

    if len(expected) != len(rows):
        fail(f"re-derived {len(expected)} maps but index has {len(rows)}")
    if len(rows) < MIN_MAPS:
        fail(f"only {len(rows)} maps")
    for r, (name, size, info, digest, count, vmin, vmax) in zip(rows, expected):
        path = data_root / r["sample_path"]
        blob = path.read_bytes()
        if r["source_member"] != name or r["source_member_size"] != size:
            fail(f"{r['sample_path']}: source member mismatch")
        if len(blob) != r["sample_size_bytes"] or r["value_count"] != count or len(blob) != 4 * count:
            fail(f"{r['sample_path']}: size mismatch")
        if count != info["ext_total"] + info["nominal"] * info["kept"] or r["pixels_kept"] != info["kept"] \
                or r["pixels_total"] != info["n"] or r["nominal_points_per_segment"] != info["nominal"] \
                or r["extend_points_total"] != info["ext_total"] or r["extend_segments_short"] != info["ext_short"]:
            fail(f"{r['sample_path']}: pixel accounting mismatch")
        if hashlib.sha256(blob).hexdigest() != digest or r["sha256"] != digest:
            fail(f"{r['sample_path']}: bytes differ from independent re-derivation")
        if (r["min"], r["max"]) != (vmin, vmax) or vmin == vmax:
            fail(f"{r['sample_path']}: min/max mismatch or constant")
        if r["encoder"] != info["encoder"]:
            fail(f"{r['sample_path']}: encoder metadata mismatch")
        low = len(set(blob[0::4]))
        if low < 16:
            fail(f"{r['sample_path']}: degenerate low byte ({low} distinct)")
    s = series[SERIES_ID]
    total_bytes = sum(r["sample_size_bytes"] for r in rows)
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    counts = sorted(r["value_count"] for r in rows)
    if counts[len(counts) // 2] < 1000 or total_bytes > 1_000_000_000:
        fail("floor/cap violated")
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("duplicate samples")
    print(f"OK samples={len(rows)} values={sum(counts)} bytes={total_bytes}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
