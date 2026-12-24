#!/usr/bin/env python3
"""Independent verification for nist_mds2_4282_memory_chip_sem_etd_se_images_u8.

Independent of build.py's per-strip walk: verify reads ImageWidth,
ImageLength and the StripOffsets array with its own minimal IFD reader,
requires the 1887 strips to be contiguous, and slices the R plane of the
first 1768 rows in one step from the contiguous pixel block.  It cross-checks
each frame's metadata against the separately downloaded NexusLIMS JSON
(Detector Name ETD, Data Dimensions (2048, 1768), pixel width, ETD
contrast/brightness), recomputes statistics, the R==G==B fraction and
sha256, and checks the index, degenerate-content policy (same thresholds as
build), duplicates, floors, cap and the manifest's sample_count and
total_size_bytes.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import statistics
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import sem_common as C  # noqa: E402

MIN_VALUES = 10_000
MIN_MEDIAN_VALUES = 1_000
MAX_BYTES = 1_000_000_000


def fail(msg: str) -> None:
    raise SystemExit(f"FATAL: {msg}")


def own_ifd(buf: bytes) -> dict[int, tuple[int, int, int]]:
    """{tag: (type, count, value_or_offset)} from the IFD at byte 8."""
    if buf[:4] != b"II*\x00" or struct.unpack_from("<I", buf, 4)[0] != 8:
        fail("not an LE TIFF with IFD at 8")
    n = struct.unpack_from("<H", buf, 8)[0]
    out = {}
    for i in range(n):
        tag, typ, cnt, val = struct.unpack_from("<HHII", buf, 10 + 12 * i)
        if typ == 3 and cnt == 1:
            val &= 0xFFFF
        out[tag] = (typ, cnt, val)
    return out


def grey_fraction_interleaved(block: bytes) -> float:
    """R==G==B fraction from the interleaved RGB block (big-endian int XOR, unlike build)."""
    r, g, b = block[0::3], block[1::3], block[2::3]
    ri = int.from_bytes(r, "big")
    x = (ri ^ int.from_bytes(g, "big")) | (ri ^ int.from_bytes(b, "big"))
    return x.to_bytes(len(r), "big").count(0) / len(r)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    args = ap.parse_args()
    root = Path(args.data_dir)
    recipe = Path(args.recipe_dir)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != C.DATASET_ID:
        fail("manifest dataset_id mismatch")
    prim = [s for s in manifest["series"] if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0]["id"] != C.SERIES_ID:
        fail(f"manifest must declare exactly one primary series {C.SERIES_ID}")
    ser = prim[0]

    files = C.load_files(recipe)
    dl = root / "downloads" / C.DATASET_ID
    idx = root / "index" / C.DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in idx.read_text().splitlines() if x.strip()]
    if [r["source_file"] for r in rows] != [f["path"] for f in files]:
        fail("index rows do not list the 62 pinned files in order")
    sdir = root / "samples" / C.DATASET_ID / C.SERIES_ID
    if sorted(p.name for p in sdir.iterdir()) != sorted(f["sample"] for f in files):
        fail("sample directory content differs from the pinned file list")

    sizes, digests, pixel_widths = [], set(), []
    for f, row in zip(files, rows):
        label = f["path"]
        tif = dl / f["local"]
        buf = tif.read_bytes()
        if len(buf) != f["tif_size"] or hashlib.sha256(buf).hexdigest() != f["tif_sha256"]:
            fail(f"{label}: source size/sha256 mismatch")
        ifd = own_ifd(buf)
        if ifd[256][2] != C.WIDTH or ifd[257][2] != C.TIFF_ROWS or ifd[259][2] != 1 or ifd[277][2] != 3:
            fail(f"{label}: width/length/compression/spp mismatch")
        typ, cnt, so_off = ifd[273]
        if typ != 4 or cnt != C.TIFF_ROWS:
            fail(f"{label}: StripOffsets type/count {typ}/{cnt}")
        offs = struct.unpack_from(f"<{cnt}I", buf, so_off)
        first = offs[0]
        if any(o != first + i * C.ROW_BYTES for i, o in enumerate(offs)):
            fail(f"{label}: strips are not contiguous")
        block = buf[first:first + C.IMG_ROWS * C.ROW_BYTES]
        expect = block[0::3]
        if first + C.TIFF_ROWS * C.ROW_BYTES > len(buf):
            fail(f"{label}: pixel block beyond file end")

        meta = json.loads((dl / (f["local"] + ".json")).read_text())
        if hashlib.sha256((dl / (f["local"] + ".json")).read_bytes()).hexdigest() != f["json_sha256"]:
            fail(f"{label}: JSON sha256 mismatch")
        nx = meta["nx_meta"]
        if nx["Detector Name"] != "ETD" or meta["Detectors"]["Name"] != "ETD":
            fail(f"{label}: JSON detector {nx['Detector Name']}")
        if nx["Data Dimensions"] != "(2048, 1768)" or meta["Image"]["ResolutionY"] != "1768":
            fail(f"{label}: JSON dimensions {nx['Data Dimensions']}")
        if meta["PrivateFei"]["DatabarHeight"] != str(C.TIFF_ROWS - C.IMG_ROWS):
            fail(f"{label}: JSON DatabarHeight {meta['PrivateFei']['DatabarHeight']}")
        if nx["Voltage (kV)"] != 30.0 or nx["Vacuum Mode"] != "High vacuum":
            fail(f"{label}: JSON beam/vacuum mismatch")
        pw = float(meta["Scan"]["PixelWidth"])
        if abs(pw - row["pixel_width_m"]) > 1e-9 * max(1.0, pw) or \
                abs(row["pixel_width_m"] - nx["Pixel Width (nm)"] * 1e-9) > 1e-4 * pw:
            fail(f"{label}: pixel width index {row['pixel_width_m']} vs JSON {pw}")
        if float(meta["ETD"]["Contrast"]) != row["etd_contrast"] or \
                float(meta["ETD"]["Brightness"]) != row["etd_brightness"]:
            fail(f"{label}: ETD contrast/brightness differ from JSON")
        pixel_widths.append(pw)

        fixed = {"dataset_id": C.DATASET_ID, "series_id": C.SERIES_ID, "numeric_kind": "uint",
                 "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                 "sample_size_bytes": C.VALUES, "value_count": C.VALUES,
                 "shape": [C.IMG_ROWS, C.WIDTH], "source_sha256": f["tif_sha256"],
                 "sample_path": f"samples/{C.DATASET_ID}/{C.SERIES_ID}/{f['sample']}"}
        for k, v in fixed.items():
            if row.get(k) != v:
                fail(f"{label}: index {k}={row.get(k)!r} != {v!r}")
        sample = (root / row["sample_path"]).read_bytes()
        if sample != expect:
            fail(f"{label}: sample differs from the R plane of rows 0..1767")
        digest = hashlib.sha256(sample).hexdigest()
        if digest != row["sha256"]:
            fail(f"{label}: sha256 differs from index")
        if digest in digests:
            fail(f"{label}: duplicate payload")
        digests.add(digest)
        st = C.stats(sample)
        gf = round(grey_fraction_interleaved(block), 6)
        crows = C.constant_row_count(sample)
        C.check_policy(st, gf, crows, label)
        for k, v in {**st, "rgb_equal_fraction": gf, "constant_rows": crows}.items():
            if row.get(k) != v:
                fail(f"{label}: index {k}={row.get(k)!r} != recomputed {v!r}")
        sizes.append(len(sample))
        print(f"ok {f['sample']}: pixel={pw:.4g} m grey={gf} mean={st['mean']} distinct={st['distinct_values']}",
              flush=True)

    total = sum(sizes)
    if len(sizes) != 62:
        fail(f"{len(sizes)} samples, expected 62")
    if total < MIN_VALUES or statistics.median(sizes) < MIN_MEDIAN_VALUES:
        fail("acceptance floors not met")
    if total > MAX_BYTES:
        fail(f"primary bytes {total} exceed cap")
    if ser["sample_count"] != len(sizes) or ser["total_size_bytes"] != total:
        fail(f"manifest scope {ser['sample_count']}/{ser['total_size_bytes']} != realized {len(sizes)}/{total}")
    if (ser["numeric_kind"], ser["bit_width"], ser["endianness"]) != ("uint", 8, "little"):
        fail("manifest numeric type mismatch")
    print(f"verify ok: samples={len(sizes)} total_bytes={total} "
          f"pixel_width_range=[{min(pixel_widths):.4g}, {max(pixel_widths):.4g}] m")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
