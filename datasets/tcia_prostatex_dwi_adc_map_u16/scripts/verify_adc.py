#!/usr/bin/env python3
"""Independent verifier for tcia_prostatex_dwi_adc_map_u16.

Does not import the build module. Re-reads every pinned getImage zip, locates
the DICOM fields it needs with a separate fixed-pattern tag scan (explicit VR
little endian), re-assembles each ADC volume in InstanceNumber order, and
checks it byte-for-byte against the emitted sample, the sample index, the
download inventory, and the manifest totals. Rejects constant, low-cardinality,
mostly-zero, out-of-12-bit-range and duplicate volumes.
"""
from __future__ import annotations

from array import array
import csv
import hashlib
import json
from pathlib import Path
import struct
import sys
import tomllib
import zipfile

DATASET_ID = "tcia_prostatex_dwi_adc_map_u16"
SERIES_ID = "prostatex_skyra_adc_map_u16"
PINS_SHA256 = "e24490876f9fc7b09e2e55f7df19602fb7122ded6b5f494c22b5aa9bb30c467d"
EXPECTED_SERIES = 288
REQUIRED_INDEX = {
    "dataset_id": str, "series_id": str, "sample_path": str, "numeric_kind": str, "bit_width": int,
    "endianness": str, "element_size_bytes": int, "sample_size_bytes": int, "value_count": int,
}
PIXEL_TAG = b"\xe0\x7f\x10\x00OW\x00\x00"


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


def short_value(data: bytes, group: int, element: int, vr: bytes, limit: int) -> bytes:
    needle = struct.pack("<HH", group, element) + vr
    pos = data.find(needle, 132, limit)
    if pos < 0:
        fail(f"tag ({group:04X},{element:04X}) {vr.decode()} not found")
    length = struct.unpack_from("<H", data, pos + 6)[0]
    return data[pos + 8:pos + 8 + length]


def us_value(data: bytes, group: int, element: int, limit: int) -> int:
    raw = short_value(data, group, element, b"US", limit)
    if len(raw) != 2:
        fail(f"US ({group:04X},{element:04X}) length {len(raw)}")
    return struct.unpack("<H", raw)[0]


def str_value(data: bytes, group: int, element: int, vr: bytes, limit: int) -> str:
    return short_value(data, group, element, vr, limit).decode("latin-1").strip("\0 ")


def decode_member(data: bytes, pin: dict) -> tuple[int, bytes, int, int]:
    if data[128:132] != b"DICM":
        fail("missing DICM preamble")
    pos = data.rfind(PIXEL_TAG)
    if pos < 0:
        fail("Pixel Data OW element not found")
    length = struct.unpack_from("<I", data, pos + 8)[0]
    if pos + 12 + length != len(data):
        fail("Pixel Data is not the final element")
    limit = pos
    if str_value(data, 0x0002, 0x0010, b"UI", limit) != "1.2.840.10008.1.2.1":
        fail("transfer syntax")
    if str_value(data, 0x0020, 0x000E, b"UI", limit) != pin["series_instance_uid"]:
        fail("series UID mismatch")
    if str_value(data, 0x0010, 0x0020, b"LO", limit) != pin["patient_id"]:
        fail("patient ID mismatch")
    if str_value(data, 0x0008, 0x103E, b"LO", limit) != pin["series_description"]:
        fail("series description mismatch")
    rows = us_value(data, 0x0028, 0x0010, limit)
    cols = us_value(data, 0x0028, 0x0011, limit)
    if (us_value(data, 0x0028, 0x0100, limit), us_value(data, 0x0028, 0x0101, limit),
            us_value(data, 0x0028, 0x0103, limit)) != (16, 12, 0):
        fail("BitsAllocated/BitsStored/PixelRepresentation not 16/12/0")
    if length != rows * cols * 2:
        fail("Pixel Data length does not match Rows x Columns")
    instance = int(str_value(data, 0x0020, 0x0013, b"IS", limit))
    return instance, data[pos + 12:], rows, cols


def stats_of(payload: bytes) -> dict:
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder != "little":
        values.byteswap()
    return {
        "value_count": len(values),
        "min": min(values),
        "max": max(values),
        "distinct_values": len(set(values)),
        "zero_fraction": round(values.count(0) / len(values), 6),
        "saturated_4095_count": values.count(4095),
    }


def main() -> int:
    recipe_dir = Path(sys.argv[1])
    data_dir = Path(sys.argv[2])
    pins_raw = (recipe_dir / "pinned_series.tsv").read_bytes()
    if hashlib.sha256(pins_raw).hexdigest() != PINS_SHA256:
        fail("pinned_series.tsv checksum")
    pins = list(csv.DictReader(pins_raw.decode("utf-8").splitlines(), delimiter="\t"))
    if len(pins) != EXPECTED_SERIES or len({p["patient_id"] for p in pins}) != EXPECTED_SERIES:
        fail("pinned series count / patient uniqueness")
    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    series_meta = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series_meta) != 1 or series_meta[0]["role"] != "primary":
        fail("manifest primary series entry")
    series_meta = series_meta[0]
    download_dir = data_dir / "downloads" / DATASET_ID
    inventory = json.loads((download_dir / "download_inventory.json").read_text(encoding="utf-8"))["series"]
    index_path = data_dir / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows, expected {len(pins)}")
    sample_dir = data_dir / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory contents differ from index")
    digests = set()
    total_values = total_bytes = 0
    zero_fracs = []
    sat_total = 0
    for pin, row in zip(pins, rows):
        for key, typ in REQUIRED_INDEX.items():
            if not isinstance(row.get(key), typ):
                fail(f"index row {pin['ordinal']} field {key}")
        if (row["dataset_id"], row["series_id"], row["numeric_kind"], row["bit_width"], row["endianness"],
                row["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail(f"index row {pin['ordinal']} type fields")
        if row["series_instance_uid"] != pin["series_instance_uid"] or row["patient_id"] != pin["patient_id"]:
            fail(f"index row {pin['ordinal']} is not aligned with the pin order")
        zpath = download_dir / "images" / f"{int(pin['ordinal']):03d}_{pin['series_instance_uid']}.zip"
        slices = []
        with zipfile.ZipFile(zpath) as zf:
            names = sorted(n for n in zf.namelist() if n.lower().endswith(".dcm"))
            if len(names) != int(pin["image_count"]):
                fail(f"{zpath.name}: DICOM member count")
            inv = inventory[pin["series_instance_uid"]]
            if sorted(inv) != names:
                fail(f"{zpath.name}: member names differ from inventory")
            member_bytes = 0
            for name in names:
                data = zf.read(name)
                member_bytes += len(data)
                if hashlib.sha256(data).hexdigest() != inv[name]["sha256"]:
                    fail(f"{zpath.name}:{name}: SHA-256 differs from inventory")
                slices.append(decode_member(data, pin))
            if member_bytes != int(pin["file_size"]):
                fail(f"{zpath.name}: DICOM bytes differ from pinned FileSize")
        slices.sort(key=lambda s: s[0])
        if len({s[0] for s in slices}) != len(slices) or len({(s[2], s[3]) for s in slices}) != 1:
            fail(f"{zpath.name}: duplicate instances or inconsistent matrix")
        payload = b"".join(s[1] for s in slices)
        sample = (data_dir / row["sample_path"]).read_bytes()
        if sample != payload:
            fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
        if row["shape"] != [len(slices), slices[0][2], slices[0][3]]:
            fail(f"{row['sample_path']}: shape")
        st = stats_of(payload)
        for key, value in st.items():
            if row.get(key) != value:
                fail(f"{row['sample_path']}: index {key}={row.get(key)!r}, recomputed {value!r}")
        if row["sample_size_bytes"] != len(payload) or row["value_count"] * 2 != len(payload):
            fail(f"{row['sample_path']}: size fields")
        if row["sha256"] != hashlib.sha256(payload).hexdigest():
            fail(f"{row['sample_path']}: sha256 field")
        if st["max"] > 4095:
            fail(f"{row['sample_path']}: value above 12-bit range")
        if st["min"] == st["max"] or st["distinct_values"] < 64 or st["zero_fraction"] >= 0.95:
            fail(f"{row['sample_path']}: degenerate volume {st}")
        if st["value_count"] < 1000:
            fail(f"{row['sample_path']}: below 1,000 values")
        if row["sha256"] in digests:
            fail(f"{row['sample_path']}: duplicate volume")
        digests.add(row["sha256"])
        total_values += st["value_count"]
        total_bytes += len(payload)
        zero_fracs.append(st["zero_fraction"])
        sat_total += st["saturated_4095_count"]
    if series_meta["sample_count"] != len(rows) or series_meta["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {series_meta['sample_count']}/{series_meta['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    zero_fracs.sort()
    over80 = sum(1 for z in zero_fracs if z >= 0.8)
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"zero_fraction min/median/max={zero_fracs[0]}/{zero_fracs[len(zero_fracs) // 2]}/{zero_fracs[-1]} "
          f"volumes_zero_ge_80pct={over80} total_4095={sat_total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
