#!/usr/bin/env python3
"""Independent verification of the PV EL samples.

Re-decodes every pinned PNG with a separately written decoder (flat-buffer
in-place unfilter, own chunk walker), byte-compares each sample, recomputes
every index field and statistic, applies the same degeneracy policy as build,
checks the sample directory against the index and the manifest counts.

Usage: pvel_verify.py <data_root> <manifest.toml>
"""
from __future__ import annotations

import hashlib
import json
import sys
import tomllib
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import pvel_pins as pins  # noqa: E402

# Aggregate SHA-256 over "<sample file name>\t<sample sha256>\n" lines in index
# order, pinned from the first build (2026-11-30, 79 samples).
EXPECTED_AGGREGATE_SHA256 = "b0e05e43542bccccb3321e0fca5e61a5f404c4287fe32918441ffaebb0f3419b"


def fail(message: str) -> None:
    raise SystemExit(f"FATAL: {message}")


def walk_chunks(blob: bytes) -> list[tuple[bytes, bytes]]:
    view = memoryview(blob)
    if bytes(view[:8]) != b"\x89PNG\r\n\x1a\n":
        fail("PNG signature")
    out = []
    offset = 8
    while offset < len(blob):
        if len(blob) - offset < 12:
            fail("trailing garbage / truncated chunk")
        length = int.from_bytes(view[offset:offset + 4], "big")
        kind = bytes(view[offset + 4:offset + 8])
        stop = offset + 8 + length
        if stop + 4 > len(blob):
            fail(f"chunk {kind!r} overruns file")
        body = bytes(view[offset + 8:stop])
        if int.from_bytes(view[stop:stop + 4], "big") != zlib.crc32(body, zlib.crc32(kind)):
            fail(f"bad CRC {kind!r}")
        out.append((kind, body))
        offset = stop + 4
        if kind == b"IEND":
            break
    if not out or out[-1][0] != b"IEND" or offset != len(blob):
        fail("missing IEND or data after IEND")
    return out


def decode_b(blob: bytes) -> tuple[int, int, int, bytes]:
    chunks = walk_chunks(blob)
    kinds = [k for k, _ in chunks]
    if kinds[0] != b"IHDR" or kinds.count(b"IHDR") != 1:
        fail("IHDR placement")
    idat_positions = [i for i, k in enumerate(kinds) if k == b"IDAT"]
    if not idat_positions or idat_positions != list(range(idat_positions[0], idat_positions[-1] + 1)):
        fail("IDAT chunks missing or not consecutive")
    for k in kinds:
        if k not in (b"IHDR", b"IDAT", b"IEND") and (k in (b"PLTE", b"tRNS") or k[0] < 97):
            fail(f"disallowed chunk {k!r}")
    ihdr = chunks[0][1]
    if len(ihdr) != 13:
        fail("IHDR length")
    width = int.from_bytes(ihdr[0:4], "big")
    height = int.from_bytes(ihdr[4:8], "big")
    depth, ctype, comp, filt, lace = ihdr[8], ihdr[9], ihdr[10], ihdr[11], ihdr[12]
    if depth != 8 or ctype not in (0, 6) or comp or filt or lace:
        fail(f"IHDR fields {depth} {ctype} {comp} {filt} {lace}")
    channels = 1 if ctype == 0 else 4
    stream = b"".join(body for k, body in chunks if k == b"IDAT")
    d = zlib.decompressobj()
    buf = bytearray(d.decompress(stream))
    if not d.eof or d.unused_data or d.unconsumed_tail:
        fail("zlib stream")
    line = width * channels + 1
    if len(buf) != line * height:
        fail("inflated length")
    # In place over the flat buffer; byte j of row r lives at r*line + 1 + j.
    for r in range(height):
        base = r * line
        mode = buf[base]
        start = base + 1
        up = start - line  # same column, previous row
        if mode == 0:
            continue
        if mode > 4:
            fail(f"filter {mode}")
        for j in range(width * channels):
            pos = start + j
            left = buf[pos - channels] if j >= channels else 0
            above = buf[up + j] if r else 0
            if mode == 1:
                pred = left
            elif mode == 2:
                pred = above
            elif mode == 3:
                pred = (left + above) // 2
            else:
                corner = buf[up + j - channels] if (r and j >= channels) else 0
                est = left + above - corner
                da, db, dc = abs(est - left), abs(est - above), abs(est - corner)
                pred = left if (da <= db and da <= dc) else (above if db <= dc else corner)
            buf[pos] = (buf[pos] + pred) % 256
    pixels = bytearray(width * height * channels)
    for r in range(height):
        pixels[r * (line - 1):(r + 1) * (line - 1)] = buf[r * line + 1:(r + 1) * line]
    if ctype == 6:
        gray = bytes(pixels[0::4])
        for channel in (1, 2):
            if bytes(pixels[channel::4]) != gray:
                fail("RGBA channels differ")
        if bytes(pixels[3::4]) != b"\xff" * (width * height):
            fail("alpha not fully opaque")
        return width, height, ctype, gray
    return width, height, ctype, bytes(pixels)


def recompute_stats(pixels: bytes) -> dict:
    counts = [0] * 256
    for value, count in zip(*_histogram(pixels)):
        counts[value] = count
    total = len(pixels)
    nonzero = [v for v in range(256) if counts[v]]
    top = max(counts)
    modal = min(v for v in range(256) if counts[v] == top)
    return {
        "min_value": nonzero[0],
        "max_value": nonzero[-1],
        "distinct_values": len(nonzero),
        "modal_value": modal,
        "modal_fraction": round(top / total, 6),
        "zero_fraction": round(counts[0] / total, 6),
        "mean_value": round(sum(v * counts[v] for v in nonzero) / total, 6),
    }


def _histogram(pixels: bytes):
    values = list(range(256))
    return values, [pixels.count(v.to_bytes(1, "little")) for v in values]


def is_dark_b(pixels: bytes) -> bool:
    # Same rule as build, computed independently from a translate-based count.
    keep_bright = bytes(range(pins.DARK_BRIGHT_THRESHOLD + 1))
    bright = len(pixels.translate(None, keep_bright))
    return bright < pins.DARK_MAX_BRIGHT_FRACTION * len(pixels)


def main() -> None:
    data_root = Path(sys.argv[1]).resolve()
    manifest = tomllib.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
    download_dir = data_root / "downloads" / pins.DATASET_ID
    sample_dir = data_root / "samples" / pins.DATASET_ID / pins.SERIES_ID
    index_path = data_root / "index" / pins.DATASET_ID / "samples.jsonl"
    all_pins = pins.load_pins()
    pinned = [p for p in all_pins if p["emitted"]]
    entries = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(entries) != len(pinned):
        fail(f"index has {len(entries)} rows, expected {len(pinned)}")

    info_text = (download_dir / "FILE_INFO.CSV").read_bytes().decode("utf-8-sig")
    el_info = {}
    for line in info_text.splitlines()[1:]:
        cols = line.split(";")
        if len(cols) >= 8 and cols[1] == "EL":
            el_info[cols[0]] = (int(cols[4]), int(cols[5]), int(cols[7]))

    stem_digest = {}
    digests = set()
    total = 0
    color_counts = {0: 0, 6: 0}
    names = []
    for pin, entry in zip(pinned, entries):
        blob = (download_dir / "images" / "EL" / pin["filename"]).read_bytes()
        if len(blob) != pin["size_bytes"] or hashlib.sha256(blob).hexdigest() != pin["sha256"]:
            fail(f"{pin['filename']} size/sha256")
        width, height, ctype, gray = decode_b(blob)
        if (width, height, ctype) != (pin["width"], pin["height"], pin["color_type"]):
            fail(f"{pin['filename']} IHDR {width}x{height} ct={ctype} vs pin")
        if el_info.get(pin["filename"]) != (width, height, 8):
            fail(f"{pin['filename']} FILE_INFO.CSV mismatch {el_info.get(pin['filename'])}")
        color_counts[ctype] += 1
        sample_path = data_root / entry["sample_path"]
        if sample_path.parent != sample_dir or sample_path.name != pin["stem"] + ".u8":
            fail(f"unexpected sample path {entry['sample_path']}")
        stored = sample_path.read_bytes()
        if stored != gray:
            fail(f"{sample_path.name} differs from independent decode")
        digest = hashlib.sha256(stored).hexdigest()
        if digest in digests:
            fail(f"{sample_path.name} duplicates another sample")
        digests.add(digest)
        stem_digest[pin["filename"]] = digest
        if is_dark_b(stored):
            fail(f"{sample_path.name} meets the dark-frame rule but is emitted")
        st = recompute_stats(stored)
        if st["max_value"] == st["min_value"]:
            fail(f"{sample_path.name} constant")
        if st["distinct_values"] < pins.MIN_DISTINCT_VALUES or st["modal_fraction"] > pins.MAX_MODAL_FRACTION:
            fail(f"{sample_path.name} degenerate {st}")
        expected = {
            "dataset_id": pins.DATASET_ID,
            "series_id": pins.SERIES_ID,
            "role": "primary",
            "numeric_kind": "uint",
            "bit_width": 8,
            "endianness": "little",
            "element_size_bytes": 1,
            "sample_size_bytes": width * height,
            "value_count": width * height,
            "sample_format": pins.SAMPLE_FORMAT,
            "sample_geometry": pins.SAMPLE_GEOMETRY,
            "sample_rank": 2,
            "sample_shape": [height, width],
            "sample_axes": pins.SAMPLE_AXES,
            "natural_record_kind": pins.NATURAL_RECORD_KIND,
            "cell_id": pin["cell_id"],
            "damage_id": pin["damage_id"],
            "damage_group": pin["damage_group"],
            "source_file": "images/EL/" + pin["filename"],
            "source_file_id": pin["file_id"],
            "source_sha256": pin["sha256"],
            "source_color_type": ctype,
            "sample_sha256": digest,
            **st,
        }
        for key, value in expected.items():
            if entry.get(key) != value:
                fail(f"{sample_path.name} index field {key}: {entry.get(key)!r} != {value!r}")
        if len(stored) != entry["sample_size_bytes"]:
            fail(f"{sample_path.name} size")
        total += len(stored)
        names.append(f"{sample_path.name}\t{digest}\n")
        print(f"ok {sample_path.name} {width}x{height} ct={ctype} modal={st['modal_value']}@{st['modal_fraction']}", flush=True)

    for pin in all_pins:
        if not pin["dark_frame"]:
            continue
        blob = (download_dir / "images" / "EL" / pin["filename"]).read_bytes()
        if len(blob) != pin["size_bytes"] or hashlib.sha256(blob).hexdigest() != pin["sha256"]:
            fail(f"{pin['filename']} size/sha256")
        width, height, ctype, gray = decode_b(blob)
        if (width, height, ctype) != (pin["width"], pin["height"], pin["color_type"]):
            fail(f"{pin['filename']} IHDR vs pin")
        if not is_dark_b(gray):
            fail(f"pinned dark frame {pin['filename']} no longer meets the dark-frame rule")
        print(f"ok excluded dark frame {pin['filename']}", flush=True)
    for pin in all_pins:
        if not pin["duplicate_of"]:
            continue
        blob = (download_dir / "images" / "EL" / pin["filename"]).read_bytes()
        if len(blob) != pin["size_bytes"] or hashlib.sha256(blob).hexdigest() != pin["sha256"]:
            fail(f"{pin['filename']} size/sha256")
        width, height, ctype, gray = decode_b(blob)
        if hashlib.sha256(gray).hexdigest() != stem_digest.get(pin["duplicate_of"]):
            fail(f"excluded {pin['filename']} is not pixel-identical to {pin['duplicate_of']}")
        print(f"ok excluded duplicate {pin['filename']} == {pin['duplicate_of']}", flush=True)
    if color_counts != pins.EXPECTED_COLOR_TYPES:
        fail(f"colour types {color_counts}")
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(e["sample_path"]).name for e in entries):
        fail("sample directory contents differ from the index")
    if total != pins.EXPECTED_VALUES:
        fail(f"total values {total}")
    series = [s for s in manifest["series"] if s["id"] == pins.SERIES_ID]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest series list")
    if series[0]["sample_count"] != len(entries) or series[0]["total_size_bytes"] != total:
        fail(f"manifest counts {series[0]['sample_count']}/{series[0]['total_size_bytes']} vs {len(entries)}/{total}")
    aggregate = hashlib.sha256("".join(names).encode()).hexdigest()
    if EXPECTED_AGGREGATE_SHA256 is not None and aggregate != EXPECTED_AGGREGATE_SHA256:
        fail(f"aggregate sha256 {aggregate} != pinned {EXPECTED_AGGREGATE_SHA256}")
    print(f"verify ok samples={len(entries)} values={total} colour_types={color_counts} aggregate_sha256={aggregate}")


if __name__ == "__main__":
    main()
