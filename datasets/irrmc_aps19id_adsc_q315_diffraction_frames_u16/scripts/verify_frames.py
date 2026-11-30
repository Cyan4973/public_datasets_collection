#!/usr/bin/env python3
"""Independent verification of the IRRMC APS 19-ID ADSC Q315r frames.

Deliberately does not import irrmc_smv: the frame is re-derived with
bz2.BZ2File (multi-stream aware) and the tarfile module in streaming mode,
the SMV header is re-parsed with its own regex and regime table, statistics
are recomputed with their own code, and the samples, index, ingest stats and
manifest are cross-checked against what is on disk.
"""
from __future__ import annotations

import argparse
import bz2
import collections
import csv
import hashlib
import json
import re
import sys
import tarfile
import tomllib
from pathlib import Path

DATASET_ID = "irrmc_aps19id_adsc_q315_diffraction_frames_u16"
SERIES_ID = "adsc_q315r_sn914_diffraction_frame_u16"
PINS = Path(__file__).resolve().parent / "projects.tsv"
N = 3072
FRAME = N * N * 2

REGIME = [
    ("DIM", "2"), ("TYPE", "unsigned_short"), ("SIZE1", "3072"), ("SIZE2", "3072"), ("BIN", "2x2"),
    ("BIN_TYPE", "HW"), ("BIN_TYPE", "HW"), ("PIXEL_SIZE", "0.102588"), ("DETECTOR_SN", "914"),
    ("CCD", "TH7899"), ("CREV", "1"), ("ADC", "fast"), ("UNIF_PED", "1500"), ("IMAGE_PEDESTAL", "40"),
    ("BEAMLINE_NAME", "ID19_"), ("BYTE_ORDER", "big_endian"), ("BYTE_ORDER", "little_endian"),
]


def fail(msg: str) -> None:
    print(f"VERIFY FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def read_member(prefix: Path, want_name: str, want_size: int) -> bytes:
    with bz2.BZ2File(prefix, "rb") as raw:
        try:
            with tarfile.open(fileobj=raw, mode="r|") as tar:
                for member in tar:
                    if member.isfile() and member.name.endswith(".img"):
                        if member.name != want_name or member.size != want_size:
                            fail(f"{prefix.name}: first .img is {member.name} ({member.size} B)")
                        handle = tar.extractfile(member)
                        data = handle.read(want_size)
                        if len(data) != want_size:
                            fail(f"{prefix.name}: member truncated ({len(data)} B)")
                        return data
        except EOFError:
            fail(f"{prefix.name}: compressed prefix ends inside the frame member")
    fail(f"{prefix.name}: no .img member")
    raise AssertionError


def header_check(raw: bytes, pin: dict[str, str]) -> int:
    m = re.match(rb"\{\n(.*?)\}", raw, re.S)
    if not m:
        fail(f"{pin['project']}: no SMV header braces")
    pairs = re.findall(r"^([A-Za-z0-9_]+)=([^;\n]*);$", m.group(1).decode("ascii"), re.M)
    hb = [v.strip() for k, v in pairs if k == "HEADER_BYTES"]
    if hb != [pin["header_bytes"]]:
        fail(f"{pin['project']}: HEADER_BYTES {hb}")
    header_bytes = int(hb[0])
    if m.end() > header_bytes or raw[m.end():header_bytes].strip(b" \n\x0c\0"):
        fail(f"{pin['project']}: bad SMV header padding")
    keys = {k for k, _ in REGIME}
    got = [(k, v.strip()) for k, v in pairs if k in keys]
    if sorted(got) != sorted(REGIME):
        fail(f"{pin['project']}: SMV regime keys {got}")
    if [v for k, v in got if k == "BYTE_ORDER"] != ["big_endian", "little_endian"]:
        fail(f"{pin['project']}: BYTE_ORDER order changed")
    for key, col in (("DETECTOR_SN", None), ("DATE", "smv_date"), ("DISTANCE", "distance_mm"), ("OSC_RANGE", "osc_range_deg"), ("TIME", "exposure_s")):
        if col and [v.strip() for k, v in pairs if k == key] != [pin[col]]:
            fail(f"{pin['project']}: {key} differs from pin")
    if set(v.strip() for k, v in pairs if k == "WAVELENGTH") != {pin["wavelength_a"]}:
        fail(f"{pin['project']}: WAVELENGTH differs from pin")
    return header_bytes


def stats_of(pixels: bytes) -> dict[str, object]:
    view = memoryview(pixels).cast("H") if sys.byteorder == "little" else None
    if view is None:
        fail("big-endian host not supported by verify")
    counts = collections.Counter(view)
    values = sorted(counts)
    total = N * N
    acc = 0
    median = None
    for v in values:
        acc += counts[v]
        if acc * 2 > total:
            median = v
            break
    modal = max(counts.values())
    const_rows = sum(1 for r in range(N) if len(set(view[r * N:(r + 1) * N])) == 1)
    swapped = bytearray(pixels)
    swapped[0::2], swapped[1::2] = pixels[1::2], pixels[0::2]
    sview = memoryview(bytes(swapped)).cast("H")

    def nd(v: memoryview) -> tuple[float, int]:
        s = 0
        sub = []
        for r in range(0, N, 8):
            row = v[r * N:(r + 1) * N].tolist()
            s += sum(map(lambda a, b: abs(a - b), row[1:], row[:-1]))
            sub += row[::8]
        sub.sort()
        return s / ((N // 8) * (N - 1)), sub[len(sub) // 2]

    le_nd, le_med = nd(view)
    be_nd, be_med = nd(sview)
    return {
        "min": values[0], "max": values[-1], "median": median, "distinct": len(values),
        "modal_fraction": modal / total, "zero_fraction": counts.get(0, 0) / total,
        "saturated": counts.get(65535, 0), "above_1000": sum(c for v, c in counts.items() if v > 1000),
        "constant_rows": const_rows, "le_nd": le_nd, "be_nd": be_nd, "le_med": le_med, "be_med": be_med,
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--download-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--manifest", type=Path, required=True)
    args = ap.parse_args()
    with PINS.open(newline="", encoding="utf-8") as handle:
        pins = [{k: ("" if x == "-" else x) for k, x in row.items()} for row in csv.DictReader(handle, delimiter="\t")]
    index_path = args.data_root / "index" / DATASET_ID / "samples.jsonl"
    if not index_path.is_file():
        fail("missing samples.jsonl; run build.sh")
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != len(pins):
        fail(f"index has {len(rows)} rows, pins {len(pins)}")
    sample_dir = args.data_root / "samples" / DATASET_ID / SERIES_ID
    seen = set()
    for pin, row in zip(pins, rows):
        project = pin["project"]
        prefix = args.download_dir / f"{project}.tar.bz2.prefix"
        blob = prefix.read_bytes()
        if pin["prefix_bytes"] and int(pin["prefix_bytes"]) != len(blob):
            fail(f"{project}: prefix length differs from pin")
        if pin["prefix_sha256"] and hashlib.sha256(blob).hexdigest() != pin["prefix_sha256"]:
            fail(f"{project}: prefix SHA-256 differs from pin")
        member = read_member(prefix, pin["member"], int(pin["member_size"]))
        hb = header_check(member[:8192], pin)
        pixels = member[hb:]
        if len(pixels) != FRAME:
            fail(f"{project}: pixel block {len(pixels)} B")
        sha = hashlib.sha256(pixels).hexdigest()
        if pin["frame_sha256"] and sha != pin["frame_sha256"]:
            fail(f"{project}: frame SHA-256 differs from pin")
        if sha in seen:
            fail(f"{project}: duplicate frame")
        seen.add(sha)
        stem = pin["member"].rsplit("/", 1)[1][:-4]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{project}__{stem}.u16le"
        sample = args.data_root / rel
        if not sample.is_file() or sample.read_bytes() != pixels:
            fail(f"{project}: sample bytes differ from re-derived frame")
        st = stats_of(pixels)
        problems = []
        if st["min"] == st["max"] or st["distinct"] < 256:
            problems.append("degenerate")
        if st["modal_fraction"] > 0.5 or st["zero_fraction"] > 0.5:
            problems.append("dominated by one value")
        if not 41 <= st["median"] <= 4000:
            problems.append(f"median {st['median']}")
        if st["max"] < 1000 or st["above_1000"] < 20:
            problems.append("no diffraction signal")
        if st["le_nd"] <= 0 or st["be_nd"] / st["le_nd"] < 10.0:
            problems.append("byte-order evidence weak")
        if st["constant_rows"] > 64:
            problems.append("constant rows")
        if problems:
            fail(f"{project}: {problems}")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel, "numeric_kind": "uint",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2, "sample_size_bytes": FRAME,
            "value_count": N * N, "sha256": sha, "min": st["min"], "max": st["max"], "median": st["median"],
            "saturated_65535": st["saturated"], "project": project, "doi": pin["doi"], "source_url": pin["url"],
            "source_member": pin["member"], "shape": [N, N],
        }
        for key, value in expect.items():
            if row.get(key) != value:
                fail(f"{project}: index {key}={row.get(key)!r}, expected {value!r}")
        if abs(row.get("zero_fraction", -1) - st["zero_fraction"]) > 1e-6:
            fail(f"{project}: index zero_fraction mismatch")
        print(f"verified {project} median={st['median']} max={st['max']} saturated={st['saturated']} "
              f"zero={st['zero_fraction']:.4f} nd_le={st['le_nd']:.2f} nd_be={st['be_nd']:.1f} "
              f"med_le={st['le_med']} med_be={st['be_med']}", flush=True)
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory does not match the index")
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != FRAME * len(rows):
        fail(f"manifest sample_count/total_size_bytes {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{FRAME * len(rows)}")
    stats = json.loads((args.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text(encoding="utf-8"))
    if stats.get("sample_count") != len(rows) or [f["frame_sha256"] for f in stats["frames"]] != [r["sha256"] for r in rows]:
        fail("ingest_stats.json disagrees with the index")
    print(json.dumps({"verified_samples": len(rows), "total_size_bytes": FRAME * len(rows),
                      "frames_with_saturation": sum(1 for r in rows if r["saturated_65535"] > 0)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
