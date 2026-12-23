"""Independent verification for aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16.

Does not import the build modules. It re-walks each meta.bin netCDF header
with its own minimal reader, re-reads fixed_angle / pulse_width / dims and the
RHOHV/CCORH layout, re-decodes the big-endian blocks with struct, re-applies
the exclusion rules, and checks that the samples, the index and the manifest
agree byte for byte.

usage: verify_samples.py <recipe_dir> <data_root>
"""
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16"
NT, NR = 1351, 960
N = NT * NR
FILL = -32768
SER = {"RHOHV": "santa_elena_ppi2deg_rhohv_i16", "CCORH": "santa_elena_ppi2deg_ccorh_i16"}
SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}


def fail(msg):
    raise SystemExit(f"VERIFY FAILED: {msg}")


def walk_header(b):
    """Minimal independent CDF-1 walk -> (dims dict, {var: (dimnames, attrs, type, vsize, begin)})."""
    if b[:4] != b"CDF\x01":
        fail("magic")
    off = [8]

    def word():
        v = int.from_bytes(b[off[0]:off[0] + 4], "big")
        off[0] += 4
        return v

    def blob(n):
        s = b[off[0]:off[0] + n]
        off[0] += -(-n // 4) * 4
        return s

    def attlist():
        tag, cnt = word(), word()
        res = {}
        for _ in range(cnt if tag == 12 else 0):
            nm = blob(word()).decode()
            ty, k = word(), word()
            raw = blob(SIZES[ty] * k)
            res[nm] = raw if ty == 2 else struct.unpack(">" + "?bchifd"[ty] * k, raw)
        return res

    tag, cnt = word(), word()
    dims = []
    for _ in range(cnt if tag == 10 else 0):
        nm = blob(word()).decode()
        dims.append((nm, word()))
    gat = attlist()
    tag, cnt = word(), word()
    out = {}
    for _ in range(cnt if tag == 11 else 0):
        nm = blob(word()).decode()
        ids = [word() for _ in range(word())]
        at = attlist()
        ty, vs, beg = word(), word(), word()
        out[nm] = ([dims[i][0] for i in ids], at, ty, vs, beg)
    return dict(dims), gat, out


def main():
    recipe_dir, data_root = sys.argv[1], sys.argv[2]
    man = tomllib.loads(open(os.path.join(recipe_dir, "manifest.toml")).read())
    rows = [l.rstrip("\n").split("\t") for l in open(os.path.join(recipe_dir, "sources.tsv")).readlines()[1:] if l.strip()]
    dl = os.path.join(data_root, "downloads", DATASET_ID, "sweeps")
    expect_kept, expect_excl = [], []
    seen = set()
    derived = {}
    for r in rows:
        key, size, meta_len = r[2], int(r[3]), int(r[6])
        stem = os.path.basename(key).rsplit(".", 1)[0]
        meta = open(os.path.join(dl, stem, "meta.bin"), "rb").read()
        if len(meta) != meta_len or size != 49358028:
            fail(f"{stem}: meta length / file size")
        dims, gat, var = walk_header(meta)
        if (dims.get("time"), dims.get("range"), dims.get("sweep")) != (NT, NR, 1):
            fail(f"{stem}: dims {dims}")
        if gat.get("instrument_name", b"").rstrip(b"\x00") != b"9100SAN":
            fail(f"{stem}: instrument")
        fa = var["fixed_angle"]
        if struct.unpack(">f", meta[fa[4]:fa[4] + 4])[0] != 2.0:
            fail(f"{stem}: fixed_angle")
        pw = var["pulse_width"]
        if set(struct.unpack(">%df" % NT, meta[pw[4]:pw[4] + 4 * NT])) != {struct.unpack(">f", struct.pack(">f", 8e-7))[0]}:
            fail(f"{stem}: pulse_width")
        vals = {}
        for name, col in (("RHOHV", 7), ("CCORH", 9)):
            dn, at, ty, vs, beg = var[name]
            if dn != ["time", "range"] or ty != 3 or vs != 2 * N or beg != int(r[col]) or vs != int(r[col + 1]):
                fail(f"{stem}: {name} layout")
            if at.get("_FillValue") != (FILL,):
                fail(f"{stem}: {name} fill attr")
            sf = at.get("scale_factor")[0]
            if abs(sf - (1e-4 if name == "RHOHV" else 0.01)) > 1e-9:
                fail(f"{stem}: {name} scale {sf}")
            raw = open(os.path.join(dl, stem, name + ".be"), "rb").read()
            if len(raw) != 2 * N:
                fail(f"{stem}: {name} block length")
            vals[name] = struct.unpack(">%dh" % N, raw)
        rc = collections.Counter(vals["RHOHV"])
        cc = collections.Counter(vals["CCORH"])
        r_fill, c_fill = rc.get(FILL, 0), cc.get(FILL, 0)
        r_distinct = len(rc) - (1 if r_fill else 0)
        clutter = sum(c for v, c in cc.items() if v != FILL and v >= 1000)
        reasons = []
        if c_fill >= 0.80 * N:
            reasons.append("ccorh_fill")
        if r_fill > 0.01 * N:
            reasons.append("rhohv_fill")
        if r_distinct < 32:
            reasons.append("rhohv_distinct")
        if clutter < 0.002 * N:
            reasons.append("no_echo")
        les = {nm: struct.pack("<%dh" % N, *vals[nm]) for nm in vals}
        dg = {nm: hashlib.sha256(les[nm]).hexdigest() for nm in les}
        if any(x in seen for x in dg.values()):
            reasons.append("duplicate")
        if reasons:
            expect_excl.append(stem)
            continue
        seen.update(dg.values())
        expect_kept.append(stem)
        for nm in les:
            if len(set(vals[nm])) < 2:
                fail(f"{stem}: {nm} constant")
            derived[(SER[nm], stem)] = (dg[nm], vals[nm])

    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    idx = [json.loads(l) for l in open(idx_path)]
    if len(idx) != 2 * len(expect_kept):
        fail(f"index rows {len(idx)} != 2 x {len(expect_kept)} kept sweeps")
    got = set()
    per = collections.defaultdict(lambda: [0, 0, []])
    for row in idx:
        sid = row["series_id"]
        stem = os.path.basename(row["sample_path"])[:-4]
        if (sid, stem) not in derived:
            fail(f"unexpected sample {row['sample_path']}")
        for k, want in (("dataset_id", DATASET_ID), ("numeric_kind", "int"), ("bit_width", 16),
                        ("endianness", "little"), ("element_size_bytes", 2), ("value_count", N),
                        ("sample_size_bytes", 2 * N)):
            if row.get(k) != want:
                fail(f"{row['sample_path']}: {k}={row.get(k)!r}")
        if row["sample_path"] != f"samples/{DATASET_ID}/{sid}/{stem}.bin":
            fail(f"sample_path {row['sample_path']}")
        data = open(os.path.join(data_root, row["sample_path"]), "rb").read()
        dg, vals = derived[(sid, stem)]
        if len(data) != 2 * N or hashlib.sha256(data).hexdigest() != dg or row.get("sha256") != dg:
            fail(f"{row['sample_path']}: bytes differ from independent re-derivation")
        nonfill = [v for v in vals if v != FILL]
        if row.get("fill_count") != N - len(nonfill) or row.get("min") != min(nonfill) or row.get("max") != max(nonfill):
            fail(f"{row['sample_path']}: index stats")
        got.add((sid, stem))
        per[sid][0] += 1
        per[sid][1] += len(data)
        per[sid][2].append(N - len(nonfill))
    if got != set(derived):
        fail("index does not cover every kept sweep")
    for sid in SER.values():
        d = os.path.join(data_root, "samples", DATASET_ID, sid)
        on_disk = sorted(os.listdir(d))
        if on_disk != sorted(s + ".bin" for (x, s) in derived if x == sid):
            fail(f"{sid}: files on disk differ from index")
    mser = {s["id"]: s for s in man["series"]}
    for sid, (cnt, tot, fills) in per.items():
        m = mser.get(sid)
        if not m or m.get("role") != "primary":
            fail(f"{sid} missing/non-primary in manifest")
        if m["sample_count"] != cnt or m["total_size_bytes"] != tot:
            fail(f"{sid}: manifest sample_count/total_size_bytes {m['sample_count']}/{m['total_size_bytes']} != {cnt}/{tot}")
        print(f"{sid}: samples={cnt} bytes={tot} fill_share_mean={sum(fills) / len(fills) / N:.4f} "
              f"fill_share_max={max(fills) / N:.4f}")
    if len(expect_kept) < 20:
        fail("fewer than 20 kept sweeps")
    print(f"verify ok: pinned={len(rows)} kept={len(expect_kept)} excluded={len(expect_excl)} {expect_excl}")


if __name__ == "__main__":
    main()
