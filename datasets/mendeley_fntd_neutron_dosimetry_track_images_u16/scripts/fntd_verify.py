"""Verify: independently re-derive every sample from the downloaded zip prefix
(walker B + decoder B, no reader A / decoder A code), byte-compare it with the
emitted sample, recompute every index statistic, and check the index, the
ingest stats and the manifest totals. Same policy as build: all 1,800 frames
must decode; 0 and 65535 pixels are kept; degenerate or duplicate frames are
fatal."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fntd_independent as indep  # noqa: E402
import fntd_pins as P  # noqa: E402

MIN_DISTINCT = 64
MAX_MODE_SHARE = 0.5


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def main() -> None:
    data_root = Path(os.environ["DATA_ROOT"])
    dl = Path(os.environ["DOWNLOAD_DIR"])
    index_path = Path(os.environ["INDEX_DIR"]) / "samples.jsonl"
    stats_path = Path(os.environ["FILTER_DIR"]) / "ingest_stats.json"
    recipe_dir = Path(os.environ["RECIPE_DIR"])
    series_dir = Path(os.environ["SAMPLES_DIR"]) / P.SERIES_ID

    manifest = tomllib.loads((recipe_dir / "manifest.toml").read_text(encoding="utf-8"))
    if manifest.get("dataset_id") != P.DATASET_ID:
        fail("manifest dataset_id")
    prim = [s for s in manifest.get("series", []) if s.get("role") == "primary"]
    if len(prim) != 1 or prim[0].get("id") != P.SERIES_ID:
        fail("manifest must declare exactly one primary series fntd_readout_intensity_u16")
    ms = prim[0]
    if (ms.get("numeric_kind"), ms.get("bit_width"), ms.get("endianness")) != ("uint", 16, "little"):
        fail("manifest representation")

    tail = (dl / "pwh8tph424-3.cd_tail.bin").read_bytes()
    if hashlib.sha256(tail).hexdigest() != P.CD_TAIL_SHA256:
        fail("CD tail sha256")
    # Independent CD scan (names, CRC32, sizes, offsets) for cross-checking walker B.
    cd = {}
    p = 0
    for _ in range(P.ZIP_ENTRIES):
        if tail[p:p + 4] != b"PK\x01\x02":
            fail(f"CD signature at {p}")
        crc, cs, us = struct.unpack_from("<III", tail, p + 16)
        fnl, exl, cml = struct.unpack_from("<HHH", tail, p + 28)
        off = struct.unpack_from("<I", tail, p + 42)[0]
        name = tail[p + 46:p + 46 + fnl].decode("utf-8")
        cd[name] = (off, crc, cs, us)
        p += 46 + fnl + exl + cml
    if tail[p:p + 4] != b"PK\x05\x06" or p + 22 != len(tail):
        fail("EOCD position")

    prefix = (dl / "pwh8tph424-3.imagesTr_prefix.bin").read_bytes()
    if len(prefix) != P.PREFIX_LEN:
        fail("prefix length")
    prefix_sha = hashlib.sha256(prefix).hexdigest()
    if P.PREFIX_SHA256 and prefix_sha != P.PREFIX_SHA256:
        fail("prefix sha256")

    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != P.N_FRAMES:
        fail(f"{len(rows)} index rows != {P.N_FRAMES}")
    by_member = {}
    for r in rows:
        if r.get("source_member") in by_member:
            fail(f"duplicate source member {r.get('source_member')}")
        by_member[r.get("source_member")] = r

    expected_names = {f"{P.MEMBER_PREFIX}{k:04d}{P.MEMBER_SUFFIX}" for k in range(1, P.N_FRAMES + 1)}
    walked = set()
    seen_sha = set()
    total = 0
    gmin, gmax = 65535, 0
    n0 = n65535 = 0
    for off, name, crc, csize, usize, png in indep.walk_prefix(prefix):
        if name not in expected_names or name in walked:
            fail(f"unexpected or repeated member in prefix: {name}")
        walked.add(name)
        if cd.get(name) != (off, crc, csize, usize):
            fail(f"walker B disagrees with central directory for {name}")
        w, h, vals = indep.png16_to_values(png)
        if (w, h) != (P.WIDTH, P.HEIGHT):
            fail(f"{name}: {w}x{h}")
        le = vals.tobytes() if sys.byteorder == "little" else bytes(vals.tobytes()[i ^ 1] for i in range(2 * len(vals)))
        r = by_member.get(name)
        if r is None:
            fail(f"{name} missing from index")
        k = int(name[len(P.MEMBER_PREFIX):-len(P.MEMBER_SUFFIX)])
        exp_rel = f"samples/{P.DATASET_ID}/{P.SERIES_ID}/PTB_all_energies_1mm_no_background_{k:04d}.bin"
        if r["sample_path"] != exp_rel or r["case_index"] != k:
            fail(f"{name}: sample path/case index")
        sample = (data_root / r["sample_path"]).read_bytes()
        if sample != le:
            fail(f"{name}: emitted sample differs from independent decode")
        sha = hashlib.sha256(sample).hexdigest()
        if sha in seen_sha:
            fail(f"{name}: duplicate frame content")
        seen_sha.add(sha)
        hist = {}
        for v in vals:
            hist[v] = hist.get(v, 0) + 1
        vmin, vmax = min(hist), max(hist)
        mode_share = round(max(hist.values()) / len(vals), 6)
        if vmin == vmax or len(hist) < MIN_DISTINCT or mode_share > MAX_MODE_SHARE:
            fail(f"{name}: degenerate frame")
        checks = {
            "dataset_id": P.DATASET_ID, "series_id": P.SERIES_ID, "role": "primary",
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": P.FRAME_BYTES,
            "value_count": P.WIDTH * P.HEIGHT, "min": vmin, "max": vmax,
            "distinct_values": len(hist), "mode_share": mode_share,
            "n_zero": hist.get(0, 0), "n_65535": hist.get(65535, 0), "sample_sha256": sha,
            "sample_rank": 2, "sample_shape": [P.HEIGHT, P.WIDTH],
            "natural_record_kind": "fntd_confocal_readout_image",
            "source_crc32": crc, "source_png_bytes": usize,
        }
        for key, val in checks.items():
            if r.get(key) != val:
                fail(f"{name}: index field {key}={r.get(key)!r} expected {val!r}")
        total += len(sample)
        gmin, gmax = min(gmin, vmin), max(gmax, vmax)
        n0 += hist.get(0, 0)
        n65535 += hist.get(65535, 0)
    if walked != expected_names:
        fail(f"prefix holds {len(walked)} of {len(expected_names)} expected members")
    on_disk = sorted(x.name for x in series_dir.iterdir())
    if on_disk != sorted(Path(r["sample_path"]).name for r in rows):
        fail("sample directory does not match the index")
    if total != P.TOTAL_BYTES:
        fail(f"total bytes {total}")
    if int(ms.get("sample_count", -1)) != len(rows) or int(ms.get("total_size_bytes", -1)) != total:
        fail(f"manifest sample_count/total_size_bytes ({ms.get('sample_count')}, {ms.get('total_size_bytes')}) != realized ({len(rows)}, {total})")
    if total > 1_000_000_000:
        fail("primary output above 1 GB")
    stats = json.loads(stats_path.read_text(encoding="utf-8"))
    if (stats.get("frames"), stats.get("primary_bytes"), stats.get("global_min"), stats.get("global_max"),
            stats.get("n_zero"), stats.get("n_65535"), stats.get("prefix_sha256")) != (
            len(rows), total, gmin, gmax, n0, n65535, prefix_sha):
        fail("ingest stats disagree with independent recomputation")
    print(f"verified frames={len(rows)} bytes={total} min={gmin} max={gmax} zeros={n0} sat65535={n65535} prefix_sha256={prefix_sha}")


if __name__ == "__main__":
    main()
