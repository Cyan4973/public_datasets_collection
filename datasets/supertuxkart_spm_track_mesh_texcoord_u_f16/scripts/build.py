"""Build: decode the downloaded SPM meshes (local files only) into one raw
little-endian IEEE binary16 sample of first-UV-set U per mesh.

Policy (verify.py re-derives all of it independently):
  * selection = scripts/mesh_selection.py on the local central directory and
    licenses.txt files; must equal downloads/<id>/selection.tsv;
  * every selected member must still match its central-directory size/CRC-32;
  * SPMA (skinned) meshes are excluded (recorded); any other parse failure,
    or a parser that does not consume the file exactly, is fatal;
  * buffers whose material has no tex1 carry no UVs and contribute nothing;
  * per-mesh drops (recorded in build_stats.json): fewer than MIN_UV_VERTICES
    UV vertices; any NaN/Inf half pattern in U; fewer than MIN_DISTINCT
    distinct U codes or one code covering more than MAX_TOP_SHARE of U;
  * near-duplicate rule (replaces the earlier byte-identical sha256 rule):
    the survivors of the checks above are walked in descending U value count,
    then member name; candidate a is compared with every already-kept mesh b
    through U half-word code counts c and lengths n, with the exact integer
    histogram overlap s = sum_k min(c_a[k]*n_b, c_b[k]*n_a) over shared codes
    k; if 5*s >= 4*n_a*n_b (normalized overlap >= 0.80) for any kept b, a is
    dropped as dropped_near_duplicate_u_stream with duplicate_of = b (the
    first such b in kept order) and overlap = s/(n_a*n_b) rounded to 6 places.
    Byte-identical streams have overlap 1.0;
  * kept U half words are written unchanged, file order (buffer by buffer,
    vertex by vertex).
"""
import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mesh_selection  # noqa: E402
import spm  # noqa: E402
import stkzip  # noqa: E402

DATASET_ID = "supertuxkart_spm_track_mesh_texcoord_u_f16"
SERIES_ID = "texcoord_u_f16"
MIN_UV_VERTICES = 1000
MIN_DISTINCT = 32
MAX_TOP_SHARE = 0.80
NEAR_DUP_NUM, NEAR_DUP_DEN = 4, 5  # overlap >= 4/5


def hist_overlap(ca, na, cb, nb):
    """Exact integer overlap numerator s; normalized overlap is s/(na*nb)."""
    if len(cb) < len(ca):
        ca, na, cb, nb = cb, nb, ca, na
    s = 0
    for k, x in ca.items():
        y = cb.get(k)
        if y:
            s += min(x * nb, y * na)
    return s


def near_duplicates(cands):
    """cands: list of (name, Counter, n).  Return {name: (dup_of, s, n_a*n_b)} for drops."""
    kept, drops = [], {}
    for name, c, n in sorted(cands, key=lambda t: (-t[2], t[0])):
        for kname, kc, kn in kept:
            s = hist_overlap(c, n, kc, kn)
            if NEAR_DUP_DEN * s >= NEAR_DUP_NUM * n * kn:
                drops[name] = (kname, s, n * kn)
                break
        else:
            kept.append((name, c, n))
    return drops


def _near_dup_selftest():
    a = Counter({1: 50, 2: 50})
    assert hist_overlap(a, 100, a, 100) == 100 * 100
    b = Counter({1: 30, 2: 30, 3: 20, 4: 20})  # overlap 0.6
    assert hist_overlap(a, 100, b, 100) * 10 == 6 * 100 * 100
    c = Counter({1: 40, 2: 40, 5: 20})  # overlap with a: 0.8 exactly -> drop
    d = Counter({1: 200, 2: 200})  # same proportions as a, longer
    got = near_duplicates([("a", a, 100), ("b", b, 100), ("c", c, 100), ("d", d, 400)])
    assert set(got) == {"a", "c"} and got["a"][0] == "d" and got["c"][0] == "d", got


def sample_name(member):
    stem = member[:-4] if member.endswith(".spm") else member
    return re.sub(r"[^A-Za-z0-9._-]", "_", stem.replace("/", "__")) + ".bin"


def read_selection(path):
    lines = open(path, encoding="utf-8").read().splitlines()
    head = lines[0].split("\t")
    return [dict(zip(head, ln.split("\t"))) for ln in lines[1:]]


def decide(member_bytes):
    """Return (status, info) for one mesh; status 'keep' or a drop reason."""
    try:
        r = spm.parse_static(member_bytes)
    except spm.SpmError as exc:
        if "SPMA" in str(exc):
            return "excluded_skinned_spma", {}
        raise
    u = r["u"]
    info = {k: r[k] for k in ("flags", "materials", "objects", "buffers", "uv_buffers", "vertices", "uv_vertices")}
    info["u"] = u
    if len(u) < MIN_UV_VERTICES:
        return "dropped_below_min_uv_vertices", info
    nonfinite = sum(1 for h in u if (h >> 10) & 0x1F == 31)
    info["nonfinite"] = nonfinite
    if nonfinite:
        return "dropped_nonfinite_u", info
    c = Counter(u)
    info["distinct_codes"] = len(c)
    info["top_code"] = c.most_common(1)[0][0]
    info["top_code_share"] = c.most_common(1)[0][1] / len(u)
    if len(c) < MIN_DISTINCT or info["top_code_share"] > MAX_TOP_SHARE:
        return "dropped_degenerate", info
    return "keep", info


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    a = ap.parse_args()
    root = a.data_dir
    dl = os.path.join(root, "downloads", DATASET_ID)
    members = os.path.join(dl, "members")
    out_dir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(root, "index", DATASET_ID)
    filt_dir = os.path.join(root, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)

    ents = stkzip.load(os.path.join(dl, "entries.json"))
    rows, sel_stats, _rej = mesh_selection.select(ents, members)
    recorded = read_selection(os.path.join(dl, "selection.tsv"))
    if [r[0] for r in rows] != [r["name"] for r in recorded]:
        raise SystemExit("re-derived selection differs from downloads selection.tsv")

    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))

    _near_dup_selftest()
    index, decisions, attribution = [], [], []
    counts = Counter()
    staged = []
    for r in rows:
        name = r[0]
        path = os.path.join(members, name)
        data = open(path, "rb").read()
        if not stkzip.matches(ents[name], path):
            raise SystemExit("member %s no longer matches its CRC-32" % name)
        status, info = decide(data)
        u = info.pop("u", None)
        rec = {"member": name, "status": status, "member_bytes": len(data)}
        rec.update({k: v for k, v in info.items() if k != "top_code"})
        staged.append((r, rec, info, u))
    drops = near_duplicates([(rec["member"], Counter(u), len(u))
                             for _r, rec, _i, u in staged if rec["status"] == "keep"])
    for r, rec, info, u in staged:
        name, lic, licfile, upstream, copyright_, lsrc = r[0], r[7], r[6], r[8], r[9], r[10]
        if name in drops:
            dup, s, den = drops[name]
            rec["status"] = "dropped_near_duplicate_u_stream"
            rec["duplicate_of"] = dup
            rec["overlap"] = round(s / den, 6)
        status = rec["status"]
        counts[status] += 1
        decisions.append(rec)
        if status != "keep":
            continue
        blob = struct.pack("<%dH" % len(u), *u)
        digest = hashlib.sha256(blob).hexdigest()
        vals = [spm.half_to_float(h) for h in u]
        assert all(math.isfinite(v) for v in vals)
        fname = sample_name(name)
        with open(os.path.join(out_dir, fname), "wb") as f:
            f.write(blob)
        index.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": "samples/%s/%s/%s" % (DATASET_ID, SERIES_ID, fname),
            "numeric_kind": "float",
            "bit_width": 16,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 2,
            "sample_size_bytes": len(blob),
            "value_count": len(u),
            "sha256": digest,
            "source_member": name,
            "source_crc32": ents[name]["crc"],
            "license": lic,
            "license_source": lsrc,
            "licenses_txt": licfile,
            "mesh_buffers": info["buffers"],
            "uv_buffers": info["uv_buffers"],
            "mesh_vertices": info["vertices"],
            "min": min(vals),
            "max": max(vals),
            "distinct_codes": info["distinct_codes"],
            "top_code_hex": "0x%04x" % info["top_code"],
            "top_code_share": round(info["top_code_share"], 6),
        })
        attribution.append([name, lic, lsrc, licfile, upstream, copyright_])

    names = [row["sample_path"] for row in index]
    if len(set(names)) != len(names):
        raise SystemExit("sample name collision")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as f:
        for row in index:
            f.write(json.dumps(row, sort_keys=True) + "\n")
    with open(os.path.join(filt_dir, "attribution.tsv"), "w", encoding="utf-8") as f:
        f.write("member\tlicense\tlicense_source\tlicenses_txt\tupstream_name\tcredit\n")
        for a_ in attribution:
            f.write("\t".join(a_) + "\n")
    vc = sorted(row["value_count"] for row in index)
    stats = {
        "dataset_id": DATASET_ID,
        "selection": sel_stats,
        "decisions": dict(sorted(counts.items())),
        "samples": len(index),
        "total_values": sum(vc),
        "total_bytes": 2 * sum(vc),
        "median_values": vc[len(vc) // 2] if vc else 0,
        "min_values": vc[0] if vc else 0,
        "max_values": vc[-1] if vc else 0,
        "licenses_kept": dict(Counter(row["license"] for row in index).most_common()),
        "license_source_kept": dict(sorted(Counter(row["license_source"] for row in index).items())),
        "policy": {"min_uv_vertices": MIN_UV_VERTICES, "min_distinct_codes": MIN_DISTINCT,
                   "max_top_code_share": MAX_TOP_SHARE,
                   "near_duplicate_min_overlap": "%d/%d" % (NEAR_DUP_NUM, NEAR_DUP_DEN),
                   "near_duplicate_order": "descending U value count, then member name"},
        "per_mesh": decisions,
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as f:
        json.dump(stats, f, indent=1, sort_keys=True)
    print("build: selected=%d %s samples=%d values=%d bytes=%d median=%d"
          % (len(rows), " ".join("%s=%d" % kv for kv in sorted(counts.items())),
             len(index), sum(vc), 2 * sum(vc), stats["median_values"]))
    if not index:
        raise SystemExit("no samples")


if __name__ == "__main__":
    main()
