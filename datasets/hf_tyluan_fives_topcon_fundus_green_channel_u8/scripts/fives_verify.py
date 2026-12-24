#!/usr/bin/env python3
"""Independent re-derivation and checks for the FIVES green-channel samples.

Usage: fives_verify.py <data_root> <manifest.toml>

Independent of the build path where it matters:
  * PNG location: instead of the page-header reader, every `image.bytes`
    column chunk (codec UNCOMPRESSED required here) is walked by locating the
    PNG signature, following the PNG chunk lengths to IEND, and requiring the
    4-byte little-endian PLAIN length prefix just before each PNG to equal the
    PNG's extent. The count per chunk must equal the row-group row count, and
    the bytes between PNGs (page headers and level runs) must stay small.
  * PNG decode: separate chunk walker and a flat-buffer reference unfilter
    (plain loops for every filter type, textbook Paeth), green bytes taken
    from the full reconstructed RGB raster.
  * Overlay redaction: per-pixel reference re-implementation (ref_redact)
    of the top-left 112x64 camera-text blanking with its own literals,
    cross-checked against fives_common; the stored box must be uniformly the
    recomputed fill value.
  * Every sample is byte-compared to the re-derived plane; every index field
    and statistic is recomputed; the sample directory must equal the index;
    manifest sample_count / total_size_bytes must match; degenerate planes and
    duplicate planes are fatal.
Only the footer/schema parse and image_id strings come from the shared
fives_pq module (image_id is provenance, not data).
"""

from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import struct
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fives_common as C  # noqa: E402
import fives_pq as pq  # noqa: E402

SIG = b"\x89PNG\r\n\x1a\n"
MAX_GAP = 4096


class VerifyError(RuntimeError):
    pass


def png_extent(buf: bytes, start: int) -> int:
    """Return the end offset of the PNG starting at buf[start] (after IEND)."""
    pos = start + 8
    while True:
        if pos + 12 > len(buf):
            raise VerifyError(f"PNG at {start} runs past its column chunk")
        length = int.from_bytes(buf[pos : pos + 4], "big")
        ctype = buf[pos + 4 : pos + 8]
        pos += 12 + length
        if ctype == b"IEND":
            return pos


def locate_pngs(chunk: bytes, expected: int) -> list[bytes]:
    out = []
    pos = 0
    while len(out) < expected:
        nxt = chunk.find(SIG, pos)
        if nxt < 0:
            raise VerifyError(f"found {len(out)} PNGs in column chunk, expected {expected}")
        if nxt - pos > MAX_GAP:
            raise VerifyError(f"{nxt - pos} unexplained bytes before PNG {len(out)}")
        end = png_extent(chunk, nxt)
        if nxt < 4 or struct.unpack_from("<I", chunk, nxt - 4)[0] != end - nxt:
            raise VerifyError(f"PNG {len(out)}: PLAIN length prefix does not match its extent {end - nxt}")
        out.append(bytes(chunk[nxt:end]))
        pos = end
    if len(chunk) - pos > MAX_GAP or chunk.find(SIG, pos) >= 0:
        raise VerifyError("unexpected trailing PNG or bytes after the last PNG of a column chunk")
    return out


def ref_decode_green(png: bytes, width: int = C.WIDTH, height: int = C.HEIGHT) -> bytes:
    if not png.startswith(SIG):
        raise VerifyError("bad PNG signature")
    pos = 8
    chunks = []
    while pos < len(png):
        (n,) = struct.unpack(">I", png[pos : pos + 4])
        t = png[pos + 4 : pos + 8]
        d = png[pos + 8 : pos + 8 + n]
        if len(d) != n or pos + 12 + n > len(png):
            raise VerifyError("truncated PNG chunk")
        if zlib.crc32(t + d) & 0xFFFFFFFF != struct.unpack(">I", png[pos + 8 + n : pos + 12 + n])[0]:
            raise VerifyError(f"CRC mismatch in {t!r}")
        chunks.append((t, d))
        pos += 12 + n
        if t == b"IEND":
            break
    if pos != len(png) or not chunks or chunks[-1][0] != b"IEND" or chunks[0][0] != b"IHDR":
        raise VerifyError("PNG chunk sequence malformed")
    w, h, depth, ctype, comp, filt, inter = struct.unpack(">IIBBBBB", chunks[0][1])
    if (w, h, depth, ctype, comp, filt, inter) != (width, height, 8, 2, 0, 0, 0):
        raise VerifyError(f"IHDR {(w, h, depth, ctype, comp, filt, inter)} not {width}x{height} 8-bit RGB non-interlaced")
    types = [t for t, _ in chunks]
    idat_idx = [i for i, t in enumerate(types) if t == b"IDAT"]
    if not idat_idx or idat_idx != list(range(idat_idx[0], idat_idx[-1] + 1)):
        raise VerifyError("IDAT chunks missing or not consecutive")
    for t in types[1:-1]:
        if t != b"IDAT" and not (t[0] & 0x20):
            raise VerifyError(f"critical chunk {t!r} not allowed")
    raw = zlib.decompress(b"".join(d for t, d in chunks if t == b"IDAT"))
    stride = 3 * width
    if len(raw) != (stride + 1) * height:
        raise VerifyError("inflated length mismatch")
    img = bytearray(stride * height)
    for y in range(height):
        f = raw[y * (stride + 1)]
        src = y * (stride + 1) + 1
        dst = y * stride
        up = dst - stride
        for x in range(stride):
            v = raw[src + x]
            left = img[dst + x - 3] if x >= 3 else 0
            above = img[up + x] if y else 0
            ul = img[up + x - 3] if (y and x >= 3) else 0
            if f == 0:
                r = v
            elif f == 1:
                r = v + left
            elif f == 2:
                r = v + above
            elif f == 3:
                r = v + (left + above) // 2
            elif f == 4:
                p = left + above - ul
                pa, pb, pc = abs(p - left), abs(p - above), abs(p - ul)
                r = v + (left if (pa <= pb and pa <= pc) else (above if pb <= pc else ul))
            else:
                raise VerifyError(f"bad filter {f}")
            img[dst + x] = r % 256
    return bytes(img[1::3])


# Overlay redaction literals, declared here independently of fives_common and
# cross-checked against it in main(): box rows 0-111 x cols 0-63; guard =
# rows 112-175 x cols 0-63 plus rows 0-111 x cols 56-63, all <= 8; fill =
# modal value of rows 112-175 x cols 0-63 (smallest on ties), must be <= 4.
REF_BOX_ROWS, REF_BOX_COLS = 112, 64
REF_BELOW_ROWS = range(112, 176)
REF_EDGE_COLS = range(56, 64)
REF_GUARD_MAX = 8
REF_FILL_MAX = 4


def ref_redact(plane: bytes, width: int = C.WIDTH) -> tuple[bytes, int, int]:
    """Per-pixel reference redaction: returns (plane, fill, changed)."""
    hist = [0] * 256
    worst = 0
    for y in REF_BELOW_ROWS:
        for x in range(REF_BOX_COLS):
            v = plane[y * width + x]
            hist[v] += 1
            if v > worst:
                worst = v
    for y in range(REF_BOX_ROWS):
        for x in REF_EDGE_COLS:
            v = plane[y * width + x]
            if v > worst:
                worst = v
    if worst > REF_GUARD_MAX:
        raise VerifyError(f"overlay guard violated: margin value {worst} > {REF_GUARD_MAX}")
    fill = hist.index(max(hist))  # first index = smallest value among ties
    if fill > REF_FILL_MAX:
        raise VerifyError(f"overlay fill value {fill} > {REF_FILL_MAX}")
    out = bytearray(plane)
    changed = 0
    for y in range(REF_BOX_ROWS):
        for x in range(REF_BOX_COLS):
            i = y * width + x
            if out[i] != fill:
                out[i] = fill
                changed += 1
    return bytes(out), fill, changed


def box_uniform_value(plane: bytes, width: int = C.WIDTH):
    """Return the single value filling the stored box, or None if not uniform."""
    vals = {plane[y * width + x] for y in range(REF_BOX_ROWS) for x in range(REF_BOX_COLS)}
    return vals.pop() if len(vals) == 1 else None


def _verify_job(job):
    row, png, sample_path = job
    try:
        plane, fill, changed = ref_redact(ref_decode_green(png))
    except (VerifyError, zlib.error) as exc:
        return {"row": row, "error": str(exc)}
    stored = Path(sample_path).read_bytes()
    if stored != plane:
        return {"row": row, "error": f"sample {Path(sample_path).name} differs from the re-derived redacted green plane"}
    if box_uniform_value(stored) != fill:
        return {"row": row, "error": f"sample {Path(sample_path).name}: stored overlay box is not uniformly {fill}"}
    return {
        "row": row,
        "sha256": hashlib.sha256(plane).hexdigest(),
        "png_sha256": hashlib.sha256(png).hexdigest(),
        "png_bytes": len(png),
        "overlay_fill_value": fill,
        "overlay_redacted_pixels": changed,
        "stats": C.plane_stats(plane),
    }


def main(data_root: Path, manifest_path: Path) -> None:
    did = C.DATASET_ID
    manifest = tomllib.loads(manifest_path.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(series) != 1 or series[0]["id"] != C.SERIES_ID:
        raise VerifyError("manifest must declare exactly the one primary series")
    ser = series[0]
    ref_box = (0, REF_BOX_ROWS, 0, REF_BOX_COLS)
    ref_below = (REF_BELOW_ROWS.start, REF_BELOW_ROWS.stop, 0, REF_BOX_COLS)
    ref_edge = (0, REF_BOX_ROWS, REF_EDGE_COLS.start, REF_EDGE_COLS.stop)
    if (C.OVERLAY_BOX, C.OVERLAY_FILL_REGION, tuple(C.OVERLAY_GUARD_REGIONS), C.OVERLAY_GUARD_MAX, C.OVERLAY_FILL_MAX) != (
        ref_box, ref_below, (ref_below, ref_edge), REF_GUARD_MAX, REF_FILL_MAX
    ):
        raise VerifyError("overlay redaction constants differ between build (fives_common) and verify")
    parquet =data_root / "downloads" / did / C.PARQUET_NAME
    if parquet.stat().st_size != C.PARQUET_BYTES or C.sha256_file(parquet) != C.PARQUET_SHA256:
        raise VerifyError("downloaded parquet does not match the pinned size/sha256")
    index_path = data_root / "index" / did / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(index) != C.NUM_SAMPLES:
        raise VerifyError(f"index has {len(index)} rows, expected {C.NUM_SAMPLES}")

    with parquet.open("rb") as fh:
        meta = pq.read_metadata(fh, C.PARQUET_BYTES)
        leaves = pq.schema_leaves(meta)
        groups = pq.row_groups(meta)
        if [g["num_rows"] for g in groups] != C.ROW_GROUP_ROWS:
            raise VerifyError("row-group layout changed")
        jobs = []
        ids = {}
        png_sha_by_id = {}
        row = 0
        k = 0
        for gi, g in enumerate(groups):
            col = g["columns"]["image.bytes"]
            if col["codec"] != 0 or col["dictionary_page_offset"] is not None:
                raise VerifyError(f"row group {gi}: image.bytes is not an uncompressed PLAIN chunk")
            fh.seek(col["data_page_offset"])
            chunk = fh.read(col["compressed"])
            pngs = locate_pngs(chunk, g["num_rows"])
            gids = [v.decode() for v in pq.iter_byte_array_column(fh, g["columns"]["image_id"], leaves["image_id"])]
            for png, image_id in zip(pngs, gids):
                if image_id in png_sha_by_id:
                    raise VerifyError(f"duplicate image_id {image_id}")
                png_sha_by_id[image_id] = hashlib.sha256(png).hexdigest()
                if image_id in C.KNOWN_DUPLICATE_DROPS:
                    row += 1
                    continue
                rec = index[k]
                expect_name = C.sample_name(row, image_id)
                if rec["sample_path"] != f"samples/{did}/{C.SERIES_ID}/{expect_name}":
                    raise VerifyError(f"index row {k}: sample_path {rec['sample_path']} != expected {expect_name}")
                jobs.append((k, png, str(data_root / rec["sample_path"])))
                ids[k] = (row, image_id)
                row += 1
                k += 1
    if row != C.NUM_ROWS or k != C.NUM_SAMPLES:
        raise VerifyError(f"located {row} PNGs / kept {k}, expected {C.NUM_ROWS} / {C.NUM_SAMPLES}")
    for drop, keep in C.KNOWN_DUPLICATE_DROPS.items():
        if not (png_sha_by_id.get(drop) == png_sha_by_id.get(keep) == C.KNOWN_DUPLICATE_PNG_SHA256):
            raise VerifyError(f"pinned duplicate {drop} is not byte-identical to {keep}")

    workers = max(1, min(48, (os.cpu_count() or 2) - 1))
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        results = pool.map(_verify_job, jobs, chunksize=1)

    seen = set()
    total = 0
    redacted_total = 0
    for res in results:
        if "error" in res:
            raise VerifyError(f"row {res['row']}: {res['error']}")
        kk = res["row"]
        rec = index[kk]
        r, image_id = ids[kk]
        cls = C.IMAGE_ID_RE.match(image_id)
        if not cls:
            raise VerifyError(f"row {r}: bad image_id {image_id}")
        reason = C.degenerate_reason(res["stats"])
        if reason:
            raise VerifyError(f"row {r} {image_id}: degenerate plane: {reason}")
        if res["sha256"] in seen:
            raise VerifyError(f"row {r}: duplicate plane")
        seen.add(res["sha256"])
        expected = {
            "dataset_id": did,
            "series_id": C.SERIES_ID,
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": C.SAMPLE_BYTES,
            "value_count": C.SAMPLE_BYTES,
            "sample_shape": [C.HEIGHT, C.WIDTH],
            "source_row": r,
            "image_id": image_id,
            "diagnosis_group": C.CLASS_NAMES[cls.group(2)],
            "source_png_bytes": res["png_bytes"],
            "source_png_sha256": res["png_sha256"],
            "sha256": res["sha256"],
            "overlay_box": [0, REF_BOX_ROWS, 0, REF_BOX_COLS],
            "overlay_fill_value": res["overlay_fill_value"],
            "overlay_redacted_pixels": res["overlay_redacted_pixels"],
            **res["stats"],
        }
        for key, value in expected.items():
            if rec.get(key) != value:
                raise VerifyError(f"row {r}: index {key}={rec.get(key)!r}, recomputed {value!r}")
        total += C.SAMPLE_BYTES
        redacted_total += res["overlay_redacted_pixels"]

    sample_dir = data_root / "samples" / did / C.SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    listed = sorted(Path(rec["sample_path"]).name for rec in index)
    if on_disk != listed:
        raise VerifyError("sample directory contents differ from the index")
    if ser["sample_count"] != len(index) or ser["total_size_bytes"] != total:
        raise VerifyError(
            f"manifest sample_count/total_size_bytes {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(index)}/{total}"
        )
    aggregate = hashlib.sha256(
        "".join(f"{Path(rec['sample_path']).name}\t{rec['sha256']}\n" for rec in index).encode()
    ).hexdigest()
    pinned = ser.get("aggregate_sha256")
    if pinned and pinned != aggregate:
        raise VerifyError(f"aggregate sha256 {aggregate} != manifest pin {pinned}")
    ingest = json.loads((data_root / "filtered" / did / "ingest_stats.json").read_text(encoding="utf-8"))
    if ingest.get("overlay_redacted_pixels_total") != redacted_total or ingest.get("aggregate_sha256") != aggregate:
        raise VerifyError(
            f"ingest_stats overlay total {ingest.get('overlay_redacted_pixels_total')} / aggregate disagree with recomputed {redacted_total}"
        )
    print(
        f"verified samples={len(index)} total_bytes={total} overlay_redacted_pixels={redacted_total} "
        f"aggregate_sha256={aggregate} pinned={'yes' if pinned else 'no'}"
    )


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]))
    except (VerifyError, pq.ParquetError, OSError, KeyError) as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        sys.exit(1)
