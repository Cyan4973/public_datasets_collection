"""Verify: independently re-derive the SPM U samples and check every output.

Independent of build.py: its own SPM walker (cursor class over a memoryview,
per-buffer vertex layout computed up front), its own binary16 decode
(struct 'e'), and its own copy of the drop policy constants.  Shared code is
limited to the pinned zip geometry (stkzip) and the license selection rules
(mesh_selection/dep5), whose output is cross-checked against the
download-time selection.tsv.
"""
import argparse
import hashlib
import json
import os
import struct
import sys
import tomllib
import zlib
from collections import Counter

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mesh_selection  # noqa: E402
import stkzip  # noqa: E402

DATASET_ID = "supertuxkart_spm_track_mesh_texcoord_u_f16"
SERIES_ID = "texcoord_u_f16"
MIN_UV_VERTICES = 1000
MIN_DISTINCT = 32
MAX_TOP_SHARE = 0.80
FLOOR_VALUES = 10000
FLOOR_MEDIAN = 1000
CAP_BYTES = 1_000_000_000
DUP_MIN_OVERLAP = (4, 5)  # drop if overlap >= 4/5


def runs(us):
    """Sorted (code, count) run-length list of the U half words."""
    out = []
    for h in sorted(us):
        if out and out[-1][0] == h:
            out[-1][1] += 1
        else:
            out.append([h, 1])
    return out


def merged_overlap(ra, na, rb, nb):
    """Two-pointer merge over sorted runs: sum over shared codes of min(ca*nb, cb*na)."""
    i = j = tot = 0
    while i < len(ra) and j < len(rb):
        ka, kb = ra[i][0], rb[j][0]
        if ka < kb:
            i += 1
        elif kb < ka:
            j += 1
        else:
            tot += min(ra[i][1] * nb, rb[j][1] * na)
            i += 1
            j += 1
    return tot


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


class Cursor:
    def __init__(self, b):
        self.b = memoryview(b)
        self.i = 0

    def take(self, n):
        if self.i + n > len(self.b):
            raise ValueError("overrun")
        v = self.b[self.i:self.i + n]
        self.i += n
        return v

    def u8(self):
        return self.take(1)[0]

    def u16(self):
        return int.from_bytes(self.take(2), "little")

    def u32(self):
        return int.from_bytes(self.take(4), "little")


def walk(b):
    """Return ('spma', None) or ('spmn', list of U half words)."""
    c = Cursor(b)
    if bytes(c.take(2)) != b"SP":
        raise ValueError("magic")
    t = c.u8()
    if t >> 3 != 1:
        raise ValueError("version")
    t &= 0xF7
    if t == 1:
        return "spma", None
    if t == 0:
        raise ValueError("spms")
    fl = c.u8()
    c.take(24)
    mats = []
    for _ in range(c.u16()):
        a = c.u8(); c.take(a)
        b2 = c.u8(); c.take(b2)
        mats.append((a, b2))
    us = []
    for _ in range(c.u16()):
        for _ in range(c.u16()):
            vc, ic, mid = c.u32(), c.u32(), c.u16()
            if vc > 65535 or mid >= len(mats):
                raise ValueError("buffer header")
            t1, t2 = mats[mid]
            pre = 12 + (4 if fl & 1 else 0)
            post = (4 if t2 else 0) + (4 if fl & 4 else 0)
            for _ in range(vc):
                c.take(pre)
                if fl & 2 and c.u8() != 128:
                    c.take(3)
                if t1:
                    us.append(c.u16())
                    c.take(2 + post)
            c.take(ic * (2 if vc > 255 else 1))
    if c.i != len(c.b):
        raise ValueError("trailing %d bytes" % (len(c.b) - c.i))
    return "spmn", us


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    root = a.data_dir
    dl = os.path.join(root, "downloads", DATASET_ID)
    members = os.path.join(dl, "members")
    sdir = os.path.join(root, "samples", DATASET_ID, SERIES_ID)
    manifest = tomllib.load(open(os.path.join(a.recipe_dir, "manifest.toml"), "rb"))

    tail = open(os.path.join(dl, "zip_tail_cd_eocd.bin"), "rb").read()
    ents = {e["name"]: e for e in stkzip.parse_cd(tail)}
    if ents != stkzip.load(os.path.join(dl, "entries.json")):
        fail("entries.json differs from the pinned central directory")
    rows, _st, _rej = mesh_selection.select(ents, members)
    lines = open(os.path.join(dl, "selection.tsv"), encoding="utf-8").read().splitlines()
    if [r[0] for r in rows] != [ln.split("\t", 1)[0] for ln in lines[1:]]:
        fail("re-derived selection differs from selection.tsv")
    for r in rows:
        if not r[7] or r[7].lower() in ("", "na"):
            fail("empty license for %s" % r[0])

    stats = json.load(open(os.path.join(root, "filtered", DATASET_ID, "build_stats.json")))
    built_status = {m["member"]: m["status"] for m in stats["per_mesh"]}
    idx = [json.loads(x) for x in open(os.path.join(root, "index", DATASET_ID, "samples.jsonl"))]
    by_member = {row["source_member"]: row for row in idx}
    if len(by_member) != len(idx):
        fail("duplicate source_member in index")

    built = {m["member"]: m for m in stats["per_mesh"]}
    expect_keep = []
    status_counts = Counter()
    decoded = {}
    first = {}
    for r in rows:
        name = r[0]
        b = open(os.path.join(members, name), "rb").read()
        e = ents[name]
        if len(b) != e["usize"] or zlib.crc32(b) != e["crc"]:
            fail("member %s size/CRC-32 mismatch" % name)
        try:
            kind, us = walk(b)
        except ValueError as exc:
            fail("independent walker rejects %s: %s" % (name, exc))
        if kind == "spma":
            st = "excluded_skinned_spma"
        elif len(us) < MIN_UV_VERTICES:
            st = "dropped_below_min_uv_vertices"
        elif any((h & 0x7C00) == 0x7C00 for h in us):
            st = "dropped_nonfinite_u"
        else:
            rl = runs(us)
            top = max(c for _k, c in rl)
            if len(rl) < MIN_DISTINCT or top / len(us) > MAX_TOP_SHARE:
                st = "dropped_degenerate"
            else:
                st = "candidate"
                decoded[name] = (us, rl)
        first[name] = st
    # near-duplicate walk: descending U length, then member name
    kept_order = []
    dup_info = {}
    for name in sorted(decoded, key=lambda n: (-len(decoded[n][0]), n)):
        us, rl = decoded[name]
        na = len(us)
        for kname in kept_order:
            kus, krl = decoded[kname]
            nb = len(kus)
            ov = merged_overlap(rl, na, krl, nb)
            if ov * DUP_MIN_OVERLAP[1] >= DUP_MIN_OVERLAP[0] * na * nb:
                dup_info[name] = (kname, round(ov / (na * nb), 6))
                break
        else:
            kept_order.append(name)
    for r in rows:
        name = r[0]
        e = ents[name]
        st = first[name]
        if st == "candidate":
            st = "dropped_near_duplicate_u_stream" if name in dup_info else "keep"
        if st == "dropped_near_duplicate_u_stream":
            bm = built.get(name, {})
            if (bm.get("duplicate_of"), bm.get("overlap")) != dup_info[name]:
                fail("%s near-duplicate record %r/%r != verify %r"
                     % (name, bm.get("duplicate_of"), bm.get("overlap"), dup_info[name]))
        status_counts[st] += 1
        if built_status.get(name) != st:
            fail("%s: verify status %s != build status %s" % (name, st, built_status.get(name)))
        if st != "keep":
            if name in by_member:
                fail("%s indexed but should be %s" % (name, st))
            continue
        expect_keep.append(name)
        us, rl = decoded[name]
        blob = struct.pack("<%dH" % len(us), *us)
        row = by_member.get(name)
        if row is None:
            fail("%s missing from index" % name)
        path = os.path.join(root, row["sample_path"])
        sb = open(path, "rb").read()
        if sb != blob:
            fail("%s sample bytes differ from the independent decode" % name)
        vals = struct.unpack("<%de" % len(us), sb)
        exp = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "float",
            "bit_width": 16, "float_format": "ieee754", "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(sb), "value_count": len(us),
            "sha256": hashlib.sha256(sb).hexdigest(), "source_crc32": e["crc"],
            "license": r[7], "license_source": r[10], "licenses_txt": r[6],
            "min": min(vals), "max": max(vals), "distinct_codes": len(rl),
        }
        for k, v in exp.items():
            if row.get(k) != v:
                fail("%s index %s=%r expected %r" % (name, k, row.get(k), v))
        if not row["sample_path"].startswith("samples/%s/%s/" % (DATASET_ID, SERIES_ID)):
            fail("bad sample_path %s" % row["sample_path"])
        if min(vals) == max(vals):
            fail("%s constant" % name)

    if sorted(expect_keep) != sorted(by_member):
        fail("index members differ from the re-derived kept set")
    if sorted(expect_keep) != sorted(kept_order):
        fail("near-duplicate kept order inconsistent")
    sel = {r[0]: r for r in rows}
    att = open(os.path.join(root, "filtered", DATASET_ID, "attribution.tsv"), encoding="utf-8").read().splitlines()
    if att[0].split("\t") != ["member", "license", "license_source", "licenses_txt", "upstream_name", "credit"]:
        fail("attribution.tsv header")
    att_members = []
    for ln in att[1:]:
        f = ln.split("\t")
        r = sel.get(f[0])
        if r is None or f != [r[0], r[7], r[10], r[6], r[8], r[9]] or not f[5].strip():
            fail("attribution row mismatch for %s" % f[0])
        if f[2] not in ("files", "header"):
            fail("bad license_source for %s" % f[0])
        att_members.append(f[0])
    if sorted(att_members) != sorted(expect_keep):
        fail("attribution.tsv members differ from the kept set")
    on_disk = sorted(f for f in os.listdir(sdir))
    if on_disk != sorted(os.path.basename(r["sample_path"]) for r in idx):
        fail("stray or missing files in %s" % sdir)
    if dict(sorted(status_counts.items())) != stats["decisions"]:
        fail("decision counts differ from build_stats.json")

    vcs = sorted(r["value_count"] for r in idx)
    total_values, total_bytes = sum(vcs), sum(r["sample_size_bytes"] for r in idx)
    median = vcs[len(vcs) // 2]
    if not (total_values >= FLOOR_VALUES or total_bytes >= 100_000):
        fail("aggregate floor not met")
    if median < FLOOR_MEDIAN:
        fail("median %d below floor" % median)
    if total_bytes > CAP_BYTES:
        fail("over the 1 GB cap")
    ser = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    s = ser[0]
    if s.get("float_format") != "ieee754" or s.get("bit_width") != 16 or s.get("numeric_kind") != "float":
        fail("manifest series type fields")
    if s["sample_count"] != len(idx) or s["total_size_bytes"] != total_bytes:
        fail("manifest sample_count/total_size_bytes %s/%s != realized %d/%d"
             % (s["sample_count"], s["total_size_bytes"], len(idx), total_bytes))
    print("verify ok: samples=%d values=%d bytes=%d median=%d min=%d max=%d decisions=%s"
          % (len(idx), total_values, total_bytes, median, vcs[0], vcs[-1], dict(sorted(status_counts.items()))))


if __name__ == "__main__":
    main()
