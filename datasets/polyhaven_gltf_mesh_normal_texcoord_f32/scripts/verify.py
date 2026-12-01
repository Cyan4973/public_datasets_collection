"""Independent verification for polyhaven_gltf_mesh_normal_texcoord_f32.

Usage: python3 -I verify.py <repo_root> <data_dir>
Does not import the build-side glTF reader. Re-derives every sample from the
pinned local .gltf/.bin pair with its own accessor walk (element-by-element
struct.unpack_from, honouring byteStride and byteOffset), compares bytes,
checks the index schema, manifest totals, and rejects degenerate output.
"""

import hashlib
import json
import math
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "polyhaven_gltf_mesh_normal_texcoord_f32"
SERIES = {"NORMAL": ("vertex_normal_f32", 3, "VEC3"), "TEXCOORD_0": ("vertex_texcoord0_f32", 2, "VEC2")}
LEGACY_SERIES = "vertex_normal_f32"
ROUND4_SERIES = "vertex_normal_round4_f32"
RENORM4_SERIES = "vertex_normal_renorm4_f32"
UV_SERIES = "vertex_texcoord0_f32"
NORMAL_SERIES = (LEGACY_SERIES, ROUND4_SERIES, RENORM4_SERIES)
VERSION_RE = re.compile(r"^Khronos glTF Blender I/O v(\d+)\.(\d+)\.(\d+)$")
TRIVIAL = {0.0, 0.5, -0.5, 1.0, -1.0}  # -0.0 == 0.0
FULL_MAX_LATTICE_SHARE = 0.5   # 4-decimal per-component share cap outside the round4 series
INT16_EXCLUDE = 0.02           # legacy normal sample excluded when int16_share >= this
UV_DEC6_EXCLUDE = 0.20         # TEXCOORD_0 sample excluded when uv_dec6_share >= this
RENORM4_MIN = 0.80             # every renorm4 sample needs renorm4_share >= this
LEGACY_RENORM4_MAX = 0.60      # every legacy sample needs renorm4_share < this
REQUIRED = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"]


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def walk(doc, blob, attr, ncomp, typ):
    """Return list of float32 values for attr over all primitives, dedup by accessor index."""
    out = []
    done = set()
    for mesh in doc["meshes"]:
        for prim in mesh["primitives"]:
            idx = prim["attributes"].get(attr)
            if idx is None or idx in done:
                continue
            done.add(idx)
            acc = doc["accessors"][idx]
            if acc["componentType"] != 5126 or acc["type"] != typ or "sparse" in acc or acc.get("normalized"):
                fail(f"ineligible accessor {attr} {idx}")
            bv = doc["bufferViews"][acc["bufferView"]]
            stride = bv.get("byteStride") or 4 * ncomp
            start = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
            end_limit = bv.get("byteOffset", 0) + bv["byteLength"]
            fmt = "<" + "f" * ncomp
            for i in range(acc["count"]):
                o = start + i * stride
                if o + 4 * ncomp > end_limit:
                    fail(f"accessor {idx} overruns bufferView")
                out.extend(struct.unpack_from(fmt, blob, o))
    return out


def f32(x):
    return struct.unpack("<f", struct.pack("<f", x))[0]


def on_round4(x):
    return f32(round(x, 4)) == x


def regime(generator):
    m = VERSION_RE.fullmatch(generator)
    if m is None:
        fail(f"generator does not parse: {generator!r}")
    major, minor, patch = map(int, m.groups())
    if (major, minor) == (3, 5):
        if patch != 30:
            fail(f"unexpected v3.5.x generator {generator!r}")
        return ROUND4_SERIES
    return RENORM4_SERIES if (major, minor) >= (3, 6) else LEGACY_SERIES


def share_renorm4(v):
    tested = hit = 0
    for i in range(0, len(v), 3):
        n = v[i:i + 3]
        r = [round(c, 4) for c in n]
        if [f32(c) for c in r] == n:
            continue
        length = math.sqrt(sum(c * c for c in r))
        if length == 0:
            continue
        tested += 1
        if all(abs(f32(rc / length) - c) <= 2.5e-7 for rc, c in zip(r, n)):
            hit += 1
    return hit / tested if tested else 0.0


def share_lattice(v, on_lattice):
    nt = [x for x in v if x not in TRIVIAL]
    return sum(map(on_lattice, nt)) / len(nt) if nt else 0.0


def share_int16(v):
    return share_lattice(v, lambda x: f32(round(x * 32767) / 32767) == x)


def share_uv_dec6(v):
    return share_lattice(v, lambda x: f32(round(x, 6)) == x)


def main(repo, data_dir):
    recipe = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    base = os.path.join(repo, data_dir)
    manifest = tomllib.load(open(os.path.join(recipe, "manifest.toml"), "rb"))
    idx_path = os.path.join(base, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_path = {}
    for r in rows:
        for k in REQUIRED:
            if k not in r:
                fail(f"index row missing {k}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != (
                DATASET_ID, "float", 32, "little", 4):
            fail(f"bad index schema {r['sample_path']}")
        if r["sample_size_bytes"] != 4 * r["value_count"]:
            fail("size/value mismatch")
        p = os.path.join(base, r["sample_path"])
        if os.path.getsize(p) != r["sample_size_bytes"]:
            fail(f"file size mismatch {p}")
        by_path[r["sample_path"]] = r
    if len(by_path) != len(rows):
        fail("duplicate sample paths")

    sel = []
    with open(os.path.join(recipe, "selection.tsv")) as fh:
        cols = fh.readline().rstrip("\n").split("\t")
        sel = [dict(zip(cols, l.rstrip("\n").split("\t"))) for l in fh if l.strip()]
    stats = json.load(open(os.path.join(base, "filtered", DATASET_ID, "ingest_stats.json")))
    skipped_assets = {s["asset_id"] for s in stats["build_skips"] if "series" not in s}
    skipped_series = {(s["asset_id"], s["series"]) for s in stats["build_skips"] if "series" in s}

    expected_paths = set()
    regime_paths = {s: set() for s in NORMAL_SERIES}
    want_skips = set()
    max_full_share = 0.0
    ext = {"renorm4_min": 1.0, "legacy_renorm4_max": 0.0, "legacy_int16_max": 0.0, "uv_dec6_max": 0.0}
    nonunit_total = 0
    normal_total = 0
    for r in sel:
        aid = r["asset_id"]
        g = open(os.path.join(base, "downloads", DATASET_ID, "gltf", aid + ".gltf"), "rb").read()
        b = open(os.path.join(base, "downloads", DATASET_ID, "bin", aid + ".bin"), "rb").read()
        if hashlib.md5(g).hexdigest() != r["gltf_md5"] or hashlib.md5(b).hexdigest() != r["bin_md5"]:
            fail(f"{aid}: pinned md5 mismatch")
        doc = json.loads(g)
        if doc.get("asset", {}).get("generator", "") != r["generator"]:
            fail(f"{aid}: glTF asset.generator differs from selection.tsv")
        nseries = regime(r["generator"])
        if regime(doc["asset"]["generator"]) != nseries:
            fail(f"{aid}: regime differs between selection.tsv and glTF generator")
        for e in doc.get("extensionsUsed", []) + doc.get("extensionsRequired", []):
            if not (e.startswith("KHR_materials_") or e == "KHR_texture_transform"):
                fail(f"{aid}: geometry-affecting extension {e}")
        if any(p.get("extensions") for m in doc["meshes"] for p in m["primitives"]) or len(doc["buffers"]) != 1:
            fail(f"{aid}: ineligible glTF")
        if doc["buffers"][0]["byteLength"] != len(b):
            fail(f"{aid}: buffer length")
        vals = {a: walk(doc, b, a, nc, typ) for a, (_, nc, typ) in SERIES.items()}
        finite = all(math.isfinite(x) for v in vals.values() for x in v)
        if aid in skipped_assets:
            if finite:
                fail(f"{aid}: build skipped a finite asset")
            continue
        if not finite:
            fail(f"{aid}: non-finite values but not skipped")
        for attr, (series, nc, _) in SERIES.items():
            if attr == "NORMAL":
                series = nseries
            v = vals[attr]
            if not v:
                if attr == "NORMAL":
                    fail(f"{aid}: no normals")
                continue
            rel = os.path.join("samples", DATASET_ID, series, aid + ".bin")
            data = struct.pack(f"<{len(v)}f", *v)
            if len(set(data[i:i + 4] for i in range(0, len(data), 4))) < 8:
                want_skips.add((aid, series))
                continue
            if series == LEGACY_SERIES:
                i16 = share_int16(v)
                if i16 >= INT16_EXCLUDE:
                    want_skips.add((aid, series))
                    continue
                ext["legacy_int16_max"] = max(ext["legacy_int16_max"], i16)
            if series == UV_SERIES:
                u6 = share_uv_dec6(v)
                if u6 >= UV_DEC6_EXCLUDE:
                    want_skips.add((aid, series))
                    continue
                ext["uv_dec6_max"] = max(ext["uv_dec6_max"], u6)
            if series in (LEGACY_SERIES, RENORM4_SERIES):
                rn = share_renorm4(v)
                if series == RENORM4_SERIES:
                    if rn < RENORM4_MIN:
                        fail(f"{aid}: renorm4_share {rn:.4f} < {RENORM4_MIN} in {series}")
                    ext["renorm4_min"] = min(ext["renorm4_min"], rn)
                else:
                    if rn >= LEGACY_RENORM4_MAX:
                        fail(f"{aid}: renorm4_share {rn:.4f} >= {LEGACY_RENORM4_MAX} in {series}")
                    ext["legacy_renorm4_max"] = max(ext["legacy_renorm4_max"], rn)
            expected_paths.add(rel)
            row = by_path.get(rel)
            if row is None:
                fail(f"missing index row {rel}")
            data = struct.pack(f"<{len(v)}f", *v)
            disk = open(os.path.join(base, rel), "rb").read()
            if disk != data:
                fail(f"{rel}: bytes differ from independent re-derivation")
            if hashlib.sha256(disk).hexdigest() != row.get("sha256"):
                fail(f"{rel}: sha256 mismatch")
            if row["value_count"] != len(v) or len(v) % nc:
                fail(f"{rel}: value count")
            if row.get("min") != min(v) or row.get("max") != max(v):
                fail(f"{rel}: min/max mismatch {row.get('min')} {min(v)} {row.get('max')} {max(v)}")
            if series == ROUND4_SERIES:
                try:
                    off = sum(1 for x in v if not on_round4(x))
                except Exception as exc:  # noqa: BLE001
                    fail(f"{rel}: round4 lattice check raised {exc!r}")
                if off:
                    fail(f"{rel}: {off} values off the 4-decimal float32 lattice in round4 series")
                regime_paths[series].add(rel)
            elif attr == "NORMAL":
                regime_paths[series].add(rel)
                nontriv = [x for x in v if x not in TRIVIAL]
                share = (sum(1 for x in nontriv if on_round4(x)) / len(nontriv)) if nontriv else 0.0
                max_full_share = max(max_full_share, share)
                if share >= FULL_MAX_LATTICE_SHARE:
                    fail(f"{rel}: {share:.1%} of non-trivial normal values lie on the 4-decimal lattice "
                         f"(per-component rounding exporter outside the round4 series)")
            if attr == "NORMAL":
                bad = 0
                for i in range(0, len(v), 3):
                    ln = math.sqrt(v[i] * v[i] + v[i + 1] * v[i + 1] + v[i + 2] * v[i + 2])
                    if abs(ln - 1.0) > 1e-2:
                        bad += 1
                normal_total += len(v) // 3
                nonunit_total += bad
                if bad > 0.05 * (len(v) // 3):
                    fail(f"{rel}: {bad} of {len(v) // 3} normals are not unit length")
    if expected_paths != set(by_path):
        fail(f"index/sample set mismatch: extra={sorted(set(by_path) - expected_paths)[:5]} "
             f"missing={sorted(expected_paths - set(by_path))[:5]}")

    if want_skips != skipped_series:
        fail(f"excluded (asset, series) set mismatch: build-only={sorted(skipped_series - want_skips)[:5]} "
             f"rule-only={sorted(want_skips - skipped_series)[:5]}")
    for series in NORMAL_SERIES:
        want = {os.path.join("samples", DATASET_ID, series, r["asset_id"] + ".bin")
                for r in sel if regime(r["generator"]) == series
                and r["asset_id"] not in skipped_assets and (r["asset_id"], series) not in want_skips}
        got = {r["sample_path"] for r in rows if r["series_id"] == series}
        if not (want == regime_paths[series] == got):
            fail(f"{series} sample set mismatch: want={len(want)} checked={len(regime_paths[series])} indexed={len(got)}")
    manifest_ids = {s["id"] for s in manifest["series"] if s.get("role") == "primary"}
    if manifest_ids != {r["series_id"] for r in rows}:
        fail(f"manifest primary series {sorted(manifest_ids)} != indexed series")

    for s in manifest["series"]:
        if s.get("role") != "primary":
            continue
        rs = [r for r in rows if r["series_id"] == s["id"]]
        n, tot = len(rs), sum(r["sample_size_bytes"] for r in rs)
        if n != s["sample_count"] or tot != s["total_size_bytes"]:
            fail(f"manifest totals for {s['id']}: realized {n} samples {tot} bytes, "
                 f"manifest {s['sample_count']} / {s['total_size_bytes']}")
        vc = sorted(r["value_count"] for r in rs)
        if vc[len(vc) // 2] < 1000:
            fail(f"{s['id']}: median sample below 1,000 values")
    total = sum(r["sample_size_bytes"] for r in rows)
    if total > 1_000_000_000:
        fail("primary output exceeds 1 GB")
    counts = {s: len(p) for s, p in regime_paths.items()}
    print(f"VERIFY OK: {len(rows)} samples, {total} bytes, normals={normal_total}, "
          f"nonunit(>1e-2)={nonunit_total}, normal_regimes={counts}, excluded={len(want_skips)}, "
          f"max_non_round4_4dec_share={max_full_share:.4f}, "
          + ", ".join(f"{k}={v:.4f}" for k, v in ext.items()))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
