"""Independent verification of the Unvanquished q3map2 BSP drawvert recipe.

usage: python3 -I verify_unv.py <recipe_dir> <data_root>

Does not import unv_common / build_unv. Re-reads every pinned dpk, re-parses the
IBSP header with a single struct format, decodes drawverts with struct.iter_unpack
('<11I' per 44-byte record), and compares the re-derived x / z bytes with the
emitted samples. Also checks index rows, per-sample sha256 and stats recomputed from
the stored float32, manifest sample_count / total_size_bytes, rejects NaN/Inf,
constant samples, duplicate payloads and below-floor output.
"""
import hashlib
import json
import os
import statistics
import struct
import sys
import tomllib
import zipfile
import zlib

DID = "unvanquished_q3map2_bsp_drawvert_x_f32"
COMP = {"drawvert_x_f32": 0, "drawvert_z_f32": 2}
REQUIRED = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count")


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def load_pins(recipe_dir):
    pins = {}
    with open(os.path.join(recipe_dir, "files.tsv"), encoding="utf-8") as fh:
        for line in fh:
            if line.startswith("#") or not line.strip():
                continue
            f = line.rstrip("\n").split("\t")
            pins[f"{f[0]}_{f[1]}"] = dict(map=f[0], version=f[1], dpk=f[2], size=int(f[3]),
                                          member=f[7], crc=int(f[8], 16), bsp_size=int(f[9]))
    if len(pins) != 11:
        fail(f"expected 11 pinned maps, got {len(pins)}")
    return pins


def derive(data_root, pin):
    path = os.path.join(data_root, "downloads", DID, pin["dpk"])
    if os.path.getsize(path) != pin["size"]:
        fail(f"{pin['dpk']} size mismatch")
    with zipfile.ZipFile(path) as zf:
        bsp = zf.read(pin["member"])
    if len(bsp) != pin["bsp_size"] or (zlib.crc32(bsp) & 0xFFFFFFFF) != pin["crc"]:
        fail(f"{pin['member']} size/CRC32 mismatch")
    hdr = struct.unpack_from("<4si34i", bsp, 0)
    if hdr[0] != b"IBSP" or hdr[1] != 46:
        fail(f"{pin['member']} not IBSP v46")
    ofs, ln = hdr[2 + 2 * 10], hdr[3 + 2 * 10]
    if ln <= 0 or ln % 44 or ofs + ln > len(bsp):
        fail(f"{pin['member']} bad drawverts lump ofs={ofs} len={ln}")
    out = {sid: bytearray() for sid in COMP}
    for rec in struct.iter_unpack("<11I", bsp[ofs:ofs + ln]):
        for sid, c in COMP.items():
            out[sid] += struct.pack("<I", rec[c])
    return {sid: bytes(b) for sid, b in out.items()}, ln // 44


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    with open(os.path.join(recipe_dir, "manifest.toml"), "rb") as fh:
        manifest = tomllib.load(fh)
    pins = load_pins(recipe_dir)
    idx_path = os.path.join(data_root, "index", DID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path, encoding="utf-8") if l.strip()]
    if len(rows) != 2 * len(pins):
        fail(f"index has {len(rows)} rows, expected {2 * len(pins)}")
    by_key = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}: {r.get('sample_path')}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"],
                r.get("float_format")) != (DID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad type fields in {r['sample_path']}")
        if r["series_id"] not in COMP:
            fail(f"unknown series {r['series_id']}")
        key = f"{r['map']}_{r['map_version']}"
        if key not in pins:
            fail(f"index row for unpinned map {key}")
        exp_path = f"samples/{DID}/{r['series_id']}/{key}.f32le.bin"
        if r["sample_path"] != exp_path:
            fail(f"unexpected sample_path {r['sample_path']}")
        by_key[(r["series_id"], key)] = r
    if len(by_key) != len(rows):
        fail("duplicate index rows")

    # every file on disk must be indexed
    for sid in COMP:
        d = os.path.join(data_root, "samples", DID, sid)
        on_disk = sorted(os.listdir(d))
        if on_disk != sorted(f"{k}.f32le.bin" for k in pins):
            fail(f"{sid}: sample directory contents differ from the pinned map list")

    totals = {sid: [0, 0] for sid in COMP}
    counts = {sid: [] for sid in COMP}
    seen = {sid: set() for sid in COMP}
    agg = hashlib.sha256()
    for key in sorted(pins):
        derived, nverts = derive(data_root, pins[key])
        for sid in COMP:
            r = by_key[(sid, key)]
            with open(os.path.join(data_root, r["sample_path"]), "rb") as fh:
                got = fh.read()
            if got != derived[sid]:
                fail(f"{r['sample_path']} differs from independent re-derivation")
            if len(got) != r["sample_size_bytes"] or r["value_count"] != nverts or len(got) != 4 * nverts:
                fail(f"{r['sample_path']} size/count mismatch")
            sha = hashlib.sha256(got).hexdigest()
            if sha != r.get("sha256"):
                fail(f"{r['sample_path']} sha256 mismatch")
            if sha in seen[sid]:
                fail(f"{r['sample_path']} duplicates another sample payload")
            seen[sid].add(sha)
            vals = [v for (v,) in struct.iter_unpack("<f", got)]
            if any(v != v or v in (float("inf"), float("-inf")) for v in vals):
                fail(f"{r['sample_path']} contains NaN/Inf")
            vmin, vmax = min(vals), max(vals)
            if vmin == vmax:
                fail(f"{r['sample_path']} is constant")
            if (vmin, vmax) != (r["min"], r["max"]):
                fail(f"{r['sample_path']} min/max {vmin},{vmax} != index {r['min']},{r['max']}")
            if len(set(got[i:i + 4] for i in range(0, len(got), 4))) < 16:
                fail(f"{r['sample_path']} has fewer than 16 distinct values (degenerate)")
            totals[sid][0] += 1
            totals[sid][1] += len(got)
            counts[sid].append(nverts)
            agg.update(sha.encode())

    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(COMP):
        fail(f"manifest series {sorted(mseries)} != {sorted(COMP)}")
    all_values = 0
    for sid, (n, b) in totals.items():
        s = mseries[sid]
        if s["role"] != "primary":
            fail(f"{sid} must be primary")
        if (s["sample_count"], s["total_size_bytes"]) != (n, b):
            fail(f"manifest {sid} sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{b}")
        if statistics.median(counts[sid]) < 1000:
            fail(f"{sid} median sample below 1000 values")
        all_values += sum(counts[sid])
    if all_values < 10000:
        fail("primary values below floor")
    print(f"verify_ok samples={len(rows)} values={all_values} bytes={sum(b for _, b in totals.values())} "
          f"median_values={statistics.median(counts['drawvert_x_f32'])} aggregate_sha256={agg.hexdigest()}")


if __name__ == "__main__":
    main()
