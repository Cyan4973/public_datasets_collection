#!/usr/bin/env python3
"""Independent verification of the textile OCT B-scan samples.

Reads the zip with its own central-directory walker and raw inflate (not
zipfile), decodes every PNG with decoder B (own chunk walker; proves the
filtered scanlines carry identical R, G, B bytes per pixel, which for bpp = 3
filters is equivalent to R == G == B after unfiltering, then unfilters the one
channel with bpp = 1), byte-compares every sample, recomputes every index
field and statistic, applies the same degeneracy policy, checks the sample
directory against the index and the manifest counts.

Usage: oct_verify.py <data_root> <manifest.toml>
"""
from __future__ import annotations

import hashlib
import json
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import oct_common as pins  # noqa: E402


class DecodeError(ValueError):
    pass


def read_zip_members(path: Path, expected_entries: int | None = None) -> dict[str, tuple[int, int, int, int, int]]:
    """name -> (local header offset, method, compressed size, size, crc32)."""
    if expected_entries is None:
        expected_entries = pins.ZIP_ENTRIES
    with path.open("rb") as handle:
        handle.seek(0, 2)
        size = handle.tell()
        handle.seek(max(0, size - 66000))
        tail = handle.read()
    eocd = tail.rfind(b"PK\x05\x06")
    if eocd < 0:
        raise DecodeError("no end-of-central-directory record")
    disk, cd_disk, n_disk, n_total, cd_size, cd_offset = struct.unpack("<HHHHII", tail[eocd + 4:eocd + 20])
    if n_disk != n_total or n_total == 0xFFFF or cd_offset == 0xFFFFFFFF:
        raise DecodeError("multi-disk or zip64 archive not expected")
    with path.open("rb") as handle:
        handle.seek(cd_offset)
        cd = handle.read(cd_size)
    out = {}
    pos = 0
    for _ in range(n_total):
        (sig, _vm, _vn, flags, method, _t, _d, crc, csize, usize, nlen, xlen, clen,
         _dn, _ia, _ea, offset) = struct.unpack("<IHHHHHHIIIHHHHHII", cd[pos:pos + 46])
        if sig != 0x02014B50:
            raise DecodeError("bad central directory signature")
        name = cd[pos + 46:pos + 46 + nlen].decode("utf-8" if flags & 0x800 else "cp437")
        if name in out:
            raise DecodeError(f"duplicate zip entry {name!r}")
        if flags & 0x1:
            raise DecodeError(f"encrypted entry {name!r}")
        out[name] = (offset, method, csize, usize, crc)
        pos += 46 + nlen + xlen + clen
    if pos != cd_size or len(out) != expected_entries:
        raise DecodeError(f"central directory walk ended at {pos}/{cd_size} with {len(out)} entries")
    return out


def read_member(handle, entry: tuple[int, int, int, int, int]) -> bytes:
    offset, method, csize, usize, crc = entry
    handle.seek(offset)
    head = handle.read(30)
    if head[:4] != b"PK\x03\x04":
        raise DecodeError("bad local header signature")
    nlen, xlen = struct.unpack("<HH", head[26:30])
    handle.seek(offset + 30 + nlen + xlen)
    comp = handle.read(csize)
    if method == 8:
        inflater = zlib.decompressobj(-15)
        data = inflater.decompress(comp) + inflater.flush()
        if not inflater.eof:
            raise DecodeError("deflate stream not terminated")
    elif method == 0:
        data = comp
    else:
        raise DecodeError(f"compression method {method}")
    if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
        raise DecodeError("member size/CRC mismatch")
    return data


def decode_b(png: bytes) -> bytes:
    if not png.startswith(b"\x89PNG\r\n\x1a\n"):
        raise DecodeError("signature")
    pos = 8
    chunks = []
    while pos < len(png):
        if pos + 12 > len(png):
            raise DecodeError("truncated chunk header")
        (length,) = struct.unpack(">I", png[pos:pos + 4])
        if pos + 12 + length > len(png):
            raise DecodeError("truncated chunk")
        kind = png[pos + 4:pos + 8]
        body = png[pos + 8:pos + 8 + length]
        if zlib.crc32(png[pos + 4:pos + 8 + length]) & 0xFFFFFFFF != struct.unpack(">I", png[pos + 8 + length:pos + 12 + length])[0]:
            raise DecodeError(f"chunk {kind!r} bad CRC")
        chunks.append((kind, body))
        pos += 12 + length
    kinds = [k for k, _ in chunks]
    if pos != len(png) or not kinds or kinds[0] != b"IHDR" or kinds[-1] != b"IEND" or kinds.count(b"IEND") != 1:
        raise DecodeError("chunk layout (IHDR first, single trailing IEND)")
    idat_idx = [i for i, k in enumerate(kinds) if k == b"IDAT"]
    if not idat_idx or idat_idx != list(range(idat_idx[0], idat_idx[-1] + 1)):
        raise DecodeError("IDAT chunks missing or not consecutive")
    for k in kinds[1:-1]:
        if k not in (b"IDAT",) and not (k[0] & 0x20):
            raise DecodeError(f"critical chunk {k!r}")
    if struct.unpack(">IIBBBBB", chunks[0][1]) != (pins.WIDTH, pins.HEIGHT, 8, 2, 0, 0, 0):
        raise DecodeError(f"IHDR {struct.unpack('>IIBBBBB', chunks[0][1])}")
    z = zlib.decompressobj()
    raw = z.decompress(b"".join(chunks[i][1] for i in idat_idx)) + z.flush()
    if not z.eof or z.unused_data:
        raise DecodeError("zlib stream end")
    w = pins.WIDTH
    line = 3 * w + 1
    if len(raw) != pins.HEIGHT * line:
        raise DecodeError("inflated length")
    # One flat output buffer; unfilter channel 0 in place (bpp = 1 over the
    # channel-0 bytes) after proving the three channels are byte-identical in
    # the filtered stream.
    out = bytearray(pins.HEIGHT * w)
    for y in range(pins.HEIGHT):
        base = y * line
        ftype = raw[base]
        scan = raw[base + 1:base + line]
        ch0 = scan[0::3]
        if scan[1::3] != ch0 or scan[2::3] != ch0:
            raise DecodeError(f"row {y}: channels differ")
        o = y * w
        out[o:o + w] = ch0
        if ftype == 0:
            continue
        up = o - w
        for x in range(w):
            a = out[o + x - 1] if x else 0
            b = out[up + x] if y else 0
            c = out[up + x - 1] if (x and y) else 0
            if ftype == 1:
                pred = a
            elif ftype == 2:
                pred = b
            elif ftype == 3:
                pred = (a + b) // 2
            elif ftype == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                pred = a if (pa <= pb and pa <= pc) else (b if pb <= pc else c)
            else:
                raise DecodeError(f"row {y}: filter {ftype}")
            out[o + x] = (out[o + x] + pred) & 255
    return bytes(out)


def stats_b(pixels: bytes) -> dict:
    hist = [0] * 256
    for value, count in __import__("collections").Counter(pixels).items():
        hist[value] = count
    n = len(pixels)
    present = [v for v in range(256) if hist[v]]
    modal = max(range(256), key=lambda v: (hist[v], -v))
    return {
        "min_value": min(present),
        "max_value": max(present),
        "distinct_values": len(present),
        "modal_value": modal,
        "modal_fraction": round(hist[modal] / n, 6),
        "zero_fraction": round(hist[0] / n, 6),
        "mean_value": round(sum(v * hist[v] for v in range(256)) / n, 6),
    }


def main() -> None:
    data_root = Path(sys.argv[1]).resolve()
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    zip_path = data_root / "downloads" / pins.DATASET_ID / pins.ZIP_NAME
    sample_root = data_root / "samples" / pins.DATASET_ID
    index_path = data_root / "index" / pins.DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / pins.DATASET_ID / "ingest_stats.json"
    members = pins.load_members()

    h = hashlib.sha256()
    with zip_path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    if zip_path.stat().st_size != pins.ZIP_SIZE or h.hexdigest() != pins.ZIP_SHA256:
        raise SystemExit("FATAL: zip size/sha256 differ from pins")
    entries = read_zip_members(zip_path)
    pngs = {n: e for n, e in entries.items() if not pins.is_ignored_entry(n)}
    if sorted(pngs) != [m["member"] for m in members]:
        raise SystemExit("FATAL: zip PNG member set differs from pins")

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != pins.EXPECTED_SAMPLES:
        raise SystemExit(f"FATAL: index has {len(rows)} rows, expected {pins.EXPECTED_SAMPLES}")
    series = [s for s in manifest["series"] if s["id"] == pins.SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        raise SystemExit("FATAL: manifest must declare exactly the one primary series")
    series = series[0]
    if series["sample_count"] != pins.EXPECTED_SAMPLES or series["total_size_bytes"] != pins.EXPECTED_VALUES:
        raise SystemExit("FATAL: manifest sample_count/total_size_bytes differ from realized output")
    if (series["numeric_kind"], series["bit_width"], series["endianness"]) != ("uint", 8, "little"):
        raise SystemExit("FATAL: manifest dtype")

    seen: set[str] = set()
    listed: set[str] = set()
    per_fabric: dict[str, int] = {}
    with zip_path.open("rb") as handle:
        for k, (m, row) in enumerate(zip(members, rows)):
            expect_path = f"samples/{pins.DATASET_ID}/{pins.SERIES_ID}/{m['fabric']}/{m['stem']}.u8"
            fixed = {
                "dataset_id": pins.DATASET_ID, "series_id": pins.SERIES_ID, "role": "primary",
                "sample_path": expect_path, "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
                "element_size_bytes": 1, "sample_size_bytes": pins.VALUES_PER_SAMPLE,
                "value_count": pins.VALUES_PER_SAMPLE, "sample_rank": 2,
                "sample_shape": [pins.HEIGHT, pins.WIDTH], "sample_axes": pins.SAMPLE_AXES,
                "natural_record_kind": pins.NATURAL_RECORD_KIND, "sample_format": pins.SAMPLE_FORMAT,
                "sample_geometry": pins.SAMPLE_GEOMETRY, "fabric_class": m["fabric_class"],
                "fabric": m["fabric"], "scan_time_hhmmss": m["scan_time"], "scan_date": "2020-07-17",
                "source_member": m["member"], "source_member_crc32": f"{m['crc32']:08x}",
            }
            for key, value in fixed.items():
                if row.get(key) != value:
                    raise SystemExit(f"FATAL: index row {k} field {key}={row.get(key)!r}, expected {value!r}")
            try:
                pixels = decode_b(read_member(handle, pngs[m["member"]]))
            except DecodeError as exc:
                raise SystemExit(f"FATAL: {m['member']}: {exc}")
            sample = (data_root / expect_path).read_bytes()
            if sample != pixels:
                raise SystemExit(f"FATAL: {expect_path} differs from independent decode")
            sha = hashlib.sha256(pixels).hexdigest()
            if row.get("sample_sha256") != sha:
                raise SystemExit(f"FATAL: {expect_path} sha256 mismatch")
            if sha in seen:
                raise SystemExit(f"FATAL: duplicate pixel payload {expect_path}")
            seen.add(sha)
            st = stats_b(pixels)
            for key, value in st.items():
                if row.get(key) != value:
                    raise SystemExit(f"FATAL: {expect_path} {key}={row.get(key)!r}, recomputed {value!r}")
            if st["distinct_values"] < pins.MIN_DISTINCT_VALUES or st["modal_fraction"] > pins.MAX_MODAL_FRACTION:
                raise SystemExit(f"FATAL: {expect_path} degenerate {st}")
            listed.add(expect_path)
            per_fabric[m["fabric"]] = per_fabric.get(m["fabric"], 0) + 1
            if (k + 1) % 100 == 0:
                print(f"verified {k + 1}/{len(rows)}", flush=True)

    on_disk = {p.relative_to(data_root).as_posix() for p in sample_root.rglob("*") if p.is_file()}
    if on_disk != listed:
        raise SystemExit(f"FATAL: sample directory differs from index: extra={sorted(on_disk - listed)[:5]}")
    if per_fabric != pins.FOLDER_COUNTS:
        raise SystemExit(f"FATAL: per-fabric counts {per_fabric}")
    summary = json.loads(stats_path.read_text(encoding="utf-8"))
    aggregate = hashlib.sha256(
        "".join(f"{r['fabric']}/{Path(r['sample_path']).name}\t{r['sample_sha256']}\n" for r in rows).encode()
    ).hexdigest()
    if summary.get("aggregate_sha256") != aggregate or summary.get("samples") != len(rows):
        raise SystemExit("FATAL: ingest_stats.json aggregate/sample count mismatch")
    total = sum(r["sample_size_bytes"] for r in rows)
    print(f"verify_ok samples={len(rows)} values={total} bytes={total} aggregate_sha256={aggregate} "
          f"max_modal_fraction={max(r['modal_fraction'] for r in rows)}")


if __name__ == "__main__":
    main()
