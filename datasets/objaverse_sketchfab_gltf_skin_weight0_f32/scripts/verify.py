"""Independent verification of objaverse_sketchfab_gltf_skin_weight0_f32.

Usage: verify.py <repo_root> <recipe_dir> <data_dir>

Does not import glbskin.py or build.py: it re-parses every GLB header,
re-walks the meshes, recomputes every WEIGHTS_0 span, re-reads the fetched
spans vertex by vertex, re-applies the exclusion rules and compares the
emitted bytes, the index, the attribution table and the manifest totals.
"""
import gzip
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

DATASET_ID = "objaverse_sketchfab_gltf_skin_weight0_f32"
SERIES_ID = "skin_weight0_f32"
GEOM_EXT = {"KHR_draco_mesh_compression", "EXT_meshopt_compression",
            "KHR_meshopt_compression", "KHR_mesh_quantization"}


def fail(msg):
    raise SystemExit(f"VERIFY FAIL: {msg}")


def header(path):
    b = open(path, "rb").read()
    magic, ver, total, jlen, jtype = struct.unpack_from("<4sIIII", b, 0)
    if magic != b"glTF" or ver != 2 or jtype != 0x4E4F534A:
        fail(f"{path}: not a GLB v2 header")
    if len(b) != 20 + jlen + 8:
        fail(f"{path}: header file length {len(b)} != {20 + jlen + 8}")
    blen, btype = struct.unpack_from("<II", b, 20 + jlen)
    if btype != 0x004E4942:
        fail(f"{path}: missing BIN chunk header")
    doc = json.loads(b[20:20 + jlen])
    return total, jlen, blen, doc


def expected_status(doc, jlen, blen):
    """Independent eligibility walk; returns (status, [(acc, abs_off, count, stride)])."""
    if doc.get("asset", {}).get("version") != "2.0":
        return "not_gltf2", []
    if (set(doc.get("extensionsUsed", [])) | set(doc.get("extensionsRequired", []))) & GEOM_EXT:
        return "geometry_extension", []
    accs = []
    for m in doc.get("meshes", []):
        for p in m.get("primitives", []):
            at = p.get("attributes", {})
            if "WEIGHTS_0" in at:
                if p.get("extensions"):
                    return "primitive_extension", []
                if "WEIGHTS_1" in at:
                    return "more_than_4_influences", []
                if at["WEIGHTS_0"] not in accs:
                    accs.append(at["WEIGHTS_0"])
    if not accs:
        return "no_skin_weights", []
    if "uri" in doc["buffers"][0]:
        return "no_glb_bin_buffer", []
    out = []
    nv = 0
    for a in accs:
        acc = doc["accessors"][a]
        if acc.get("componentType") != 5126 or acc.get("type") != "VEC4":
            return "non_float_vec4_weights", []
        if acc.get("normalized") is True:
            return "normalized_weights", []
        if "sparse" in acc or acc.get("bufferView") is None or acc.get("extensions"):
            return "sparse_or_viewless_accessor", []
        bv = doc["bufferViews"][acc["bufferView"]]
        if bv.get("buffer", 0) != 0 or bv.get("extensions"):
            return "foreign_buffer_view", []
        stride = bv.get("byteStride", 0) or 16
        if stride < 16 or stride % 4:
            return "bad_stride", []
        cnt = acc["count"]
        if cnt <= 0:
            return "empty_accessor", []
        need = (cnt - 1) * stride + 16
        if acc.get("byteOffset", 0) + need > bv["byteLength"]:
            return "accessor_overruns_view", []
        rel = bv.get("byteOffset", 0) + acc.get("byteOffset", 0)
        if rel + need > blen:
            return "accessor_overruns_bin", []
        out.append((a, 28 + jlen + rel, cnt, stride))
        nv += cnt
    if nv < 1000:
        return "fewer_than_1000_vertices", []
    if nv > 500000:
        return "more_than_500000_vertices", []
    return "ok", out


def main():
    repo_root, recipe, base = sys.argv[1:4]
    dl = f"{base}/downloads/{DATASET_ID}"
    man = tomllib.load(open(f"{recipe}/manifest.toml", "rb"))

    # Selection: realized vs pinned, and candidate set re-derived from metadata.
    sel_txt = open(f"{dl}/selection.tsv").read().splitlines()
    sel = [l.split("\t") for l in sel_txt[1:] if l]
    pin = f"{recipe}/selection.tsv"
    if os.path.isfile(pin):
        p = [l.split("\t")[:5] for l in open(pin).read().splitlines()[1:] if l]
        if p != [r[:5] for r in sel]:
            fail("downloaded selection differs from pinned selection.tsv")
    shards = [l.split("\t") for l in open(f"{recipe}/shards.tsv").read().splitlines()[1:] if l]
    meta = {}
    want = []
    for shard, size, sha in shards:
        path = f"{dl}/metadata/{shard}.json.gz"
        raw = open(path, "rb").read()
        if len(raw) != int(size) or hashlib.sha256(raw).hexdigest() != sha:
            fail(f"{shard}: metadata checksum mismatch")
        meta[shard] = json.loads(gzip.decompress(raw))
        for uid in sorted(meta[shard]):
            o = meta[shard][uid]
            if o["license"] in ("by", "cc0") and (o.get("animationCount") or 0) > 0 and o.get("isAgeRestricted") is False:
                want.append((shard, uid))
    if want != [(r[0], r[1]) for r in sel]:
        fail("selection does not equal the metadata-derived candidate set")

    # Re-derive every status and every emitted sample.
    expect = []
    skips = {}
    seen = set()
    for shard, uid, gsize, etag, status, verts, naccs in sel:
        if status in ("glb_not_found", "malformed_header"):
            continue
        total, jlen, blen, doc = header(f"{dl}/headers/{shard}/{uid}.glbhead")
        if total != int(gsize):
            fail(f"{uid}: GLB length differs from pinned size")
        st, accs = expected_status(doc, jlen, blen)
        if st != status:
            fail(f"{uid}: recorded status {status}, recomputed {st}")
        if st != "ok":
            continue
        w = bytearray()
        bad = viol = ones = 0
        dev = 0.0
        for a, off, cnt, stride in accs:
            span = open(f"{dl}/spans/{shard}/{uid}/a{a}.bin", "rb").read()
            if len(span) != (cnt - 1) * stride + 16:
                fail(f"{uid}: span a{a} length")
            for i in range(cnt):
                x0, x1, x2, x3 = struct.unpack_from("<ffff", span, i * stride)
                w += span[i * stride:i * stride + 4]
                if not all(math.isfinite(x) and 0 <= x <= 1 for x in (x0, x1, x2, x3)):
                    bad += 1
                    continue
                if x0 < max(x1, x2, x3):
                    viol += 1
                dev = max(dev, abs(x0 + x1 + x2 + x3 - 1.0))
                ones += x0 == 1.0
        n = len(w) // 4
        distinct = len({bytes(w[i:i + 4]) for i in range(0, len(w), 4)})
        if bad:
            skips[uid] = "weight_out_of_range"
        elif viol:
            skips[uid] = "not_descending_sorted"
        elif dev > 1e-5:
            skips[uid] = "not_normalized"
        elif ones / n >= 0.95:
            skips[uid] = "degenerate_rigid_rig"
        elif distinct < 8:
            skips[uid] = "degenerate_few_values"
        else:
            h = hashlib.sha256(bytes(w)).digest()
            if h in seen:
                skips[uid] = "duplicate_of_earlier_sample"
            else:
                seen.add(h)
                expect.append((shard, uid, bytes(w), distinct, meta[shard][uid]["license"]))

    stats = json.load(open(f"{base}/filtered/{DATASET_ID}/ingest_stats.json"))
    if {s["uid"]: s["reason"] for s in stats["build_skips"]} != skips:
        fail("build skip set differs from the recomputed exclusion set")

    rows = [json.loads(l) for l in open(f"{base}/index/{DATASET_ID}/samples.jsonl")]
    if len({r["sha256"] for r in rows}) != len(rows):
        fail("two index rows share a sha256 (duplicate samples)")
    if len(rows) != len(expect):
        fail(f"index has {len(rows)} rows, expected {len(expect)}")
    keys = {"dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
            "element_size_bytes", "sample_size_bytes", "value_count"}
    total_bytes = 0
    ones_all = 0
    counts = []
    for row, (shard, uid, w, distinct, lic) in zip(rows, expect):
        if not keys <= set(row):
            fail(f"index row missing keys: {keys - set(row)}")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{shard}_{uid}.bin"
        if (row["dataset_id"], row["series_id"], row["sample_path"], row["numeric_kind"], row["bit_width"],
                row["endianness"], row["element_size_bytes"], row.get("float_format")) != (
                DATASET_ID, SERIES_ID, rel, "float", 32, "little", 4, "ieee754"):
            fail(f"{uid}: index row fields")
        data = open(f"{base}/{rel}", "rb").read()
        if data != w or hashlib.sha256(data).hexdigest() != row["sha256"]:
            fail(f"{uid}: sample bytes differ from re-derived component 0")
        n = len(data) // 4
        if row["sample_size_bytes"] != len(data) or row["value_count"] != n:
            fail(f"{uid}: index size/count")
        vals = struct.unpack(f"<{n}f", data)
        if row["min"] != min(vals) or row["max"] != max(vals):
            fail(f"{uid}: index min/max")
        if min(vals) == max(vals) or distinct < 8:
            fail(f"{uid}: degenerate sample")
        if n < 1000:
            fail(f"{uid}: fewer than 1000 values")
        total_bytes += len(data)
        ones_all += sum(1 for v in vals if v == 1.0)
        counts.append(n)
        if row["license"] != {"by": "CC-BY-4.0", "cc0": "CC0-1.0"}[lic]:
            fail(f"{uid}: license")

    attr = [l.split("\t") for l in open(f"{base}/filtered/{DATASET_ID}/attribution.tsv").read().splitlines()[1:] if l]
    if [a[0] for a in attr] != [e[1] for e in expect] or any(a[5] not in ("by", "cc0") for a in attr):
        fail("attribution table does not match the emitted samples")

    total_values = total_bytes // 4
    counts.sort()
    median = counts[len(counts) // 2] if len(counts) % 2 else (counts[len(counts) // 2 - 1] + counts[len(counts) // 2]) / 2
    if total_values < 10000 or median < 1000:
        fail("acceptance floor not met")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    share = ones_all / total_values
    if share >= 0.80:
        fail(f"series-level exact-1.0 share {share:.3f} >= 0.80")
    series = [s for s in man["series"] if s.get("role") == "primary"]
    if [s["id"] for s in series] != [SERIES_ID]:
        fail("manifest primary series ids")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {len(rows)}/{total_bytes}")
    print(f"VERIFY OK: {len(rows)} samples, {total_values} values, {total_bytes} bytes, "
          f"median {median}, series exact-1.0 share {share:.4f}, build skips {len(skips)}")


if __name__ == "__main__":
    main()
