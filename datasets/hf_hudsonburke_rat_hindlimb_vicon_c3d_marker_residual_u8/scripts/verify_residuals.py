#!/usr/bin/env python3
"""Independent verifier for hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8.

Does NOT import scripts/c3d.py. Re-walks each C3D parameter section with its
own code, re-locates POINT/ANALOG parameters, recomputes the frame stride,
decodes the data section with array('f') (little-endian host check), and
re-derives every residual sample and the drop set. Then byte-compares the
sample files, recomputes every index field, and checks the manifest totals.

Usage: verify_residuals.py <data_root> <sources.tsv> <manifest.toml>
"""
import array
import hashlib
import json
import os
import re
import sys
import tomllib

DATASET_ID = "hf_hudsonburke_rat_hindlimb_vicon_c3d_marker_residual_u8"
SERIES_ID = "marker_residual_u8"

if sys.byteorder != "little":
    raise SystemExit("verify requires a little-endian host for array('f')")


def fail(msg):
    raise SystemExit("VERIFY FAIL: " + msg)


def i16(b, o):
    return int.from_bytes(b[o:o + 2], "little", signed=True)


def u16(b, o):
    return int.from_bytes(b[o:o + 2], "little", signed=False)


def f32(b, o):
    a = array.array("f")
    a.frombytes(bytes(b[o:o + 4]))
    return a[0]


def walk_params(b):
    """Return {(GROUP, PARAM): (type, dims, raw_bytes)}."""
    start = (b[0] - 1) * 512
    if b[1] != 80 or b[start + 3] != 84:
        fail("not an Intel C3D")
    end = start + 512 * b[start + 2]
    gname = {}
    entries = []
    pos = start + 4
    while pos < end:
        ln = abs(int.from_bytes(b[pos:pos + 1], "little", signed=True))
        gid = int.from_bytes(b[pos + 1:pos + 2], "little", signed=True)
        if ln == 0:
            break
        nm = bytes(b[pos + 2:pos + 2 + ln]).decode("latin-1").upper()
        link = pos + 2 + ln
        step = i16(b, link)
        q = link + 2
        if gid < 0:
            gname[-gid] = nm
        else:
            t = int.from_bytes(b[q:q + 1], "little", signed=True)
            nd = b[q + 1]
            dims = tuple(b[q + 2:q + 2 + nd])
            n = 1
            for d in dims:
                n *= d
            raw = bytes(b[q + 2 + nd:q + 2 + nd + abs(t) * n])
            entries.append((gid, nm, t, dims, raw))
        if step == 0:
            break
        pos = link + step
    return {(gname.get(g, "?"), nm): (t, dims, raw) for g, nm, t, dims, raw in entries}


def pint(P, key):
    t, dims, raw = P[key]
    if t != 2:
        fail(f"{key} not int16")
    return int.from_bytes(raw[:2], "little", signed=False)


def pfloat(P, key):
    t, dims, raw = P[key]
    if t != 4:
        fail(f"{key} not float")
    return f32(raw, 0)


def plabels(P, key):
    t, dims, raw = P[key]
    if t != -1 or len(dims) != 2:
        fail(f"{key} not a 2-D char array")
    w = dims[0]
    return [raw[i:i + w].decode("latin-1").strip(" \x00") for i in range(0, len(raw), w)]


def derive(path):
    with open(path, "rb") as fh:
        b = fh.read()
    P = walk_params(b)
    npts = pint(P, ("POINT", "USED"))
    scale = pfloat(P, ("POINT", "SCALE"))
    prate = pfloat(P, ("POINT", "RATE"))
    if abs(scale + 0.01) > 1e-7:
        fail(f"{path}: POINT:SCALE {scale}")
    if abs(prate - 200.0) > 1e-4:
        fail(f"{path}: POINT:RATE {prate}")
    if u16(b, 2) != npts or abs(f32(b, 12) - scale) > 1e-9:
        fail(f"{path}: header/parameter disagreement")
    aused = pint(P, ("ANALOG", "USED")) if ("ANALOG", "USED") in P else 0
    spf = round(pfloat(P, ("ANALOG", "RATE")) / prate) if aused else 0
    if aused * spf != u16(b, 4):
        fail(f"{path}: analog words {aused}*{spf} != header {u16(b, 4)}")
    nfr = u16(b, 8) - u16(b, 6) + 1
    ds = u16(b, 16)
    if pint(P, ("POINT", "DATA_START")) != ds:
        fail(f"{path}: DATA_START disagreement")
    labels = plabels(P, ("POINT", "LABELS"))[:npts]
    if len(labels) != npts or not all(re.fullmatch(r"\*\d+", x) for x in labels):
        fail(f"{path}: labels not unlabelled '*N': {labels[:5]}")
    words = 4 * npts + aused * spf
    off = (ds - 1) * 512
    if len(b) < off + 4 * words * nfr:
        fail(f"{path}: truncated data section")
    a = array.array("f")
    a.frombytes(b[off:off + 4 * words * nfr])
    out = bytearray(npts * nfr)
    n_inv = 0
    vmax = -1
    k = 0
    for fr in range(nfr):
        base = fr * words
        for s in range(npts):
            w = a[base + 4 * s + 3]
            if w < 0:
                out[k] = 0xFF
                n_inv += 1
            else:
                iw = int(w)
                if iw != w or iw > 255:
                    fail(f"{path}: 4th word {w} not an integer residual with zero camera mask")
                out[k] = iw
                vmax = max(vmax, iw)
            k += 1
    return out, nfr, npts, n_inv, vmax


def main():
    data_root, sources, manifest = sys.argv[1:4]
    with open(manifest, "rb") as fh:
        man = tomllib.load(fh)
    rows = []
    with open(sources) as fh:
        hdr = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            if line.strip():
                rows.append(dict(zip(hdr, line.rstrip("\n").split("\t"))))
    idx_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    with open(idx_path) as fh:
        index = [json.loads(x) for x in fh if x.strip()]
    by_src = {e["source_path"]: e for e in index}
    if len(by_src) != len(index):
        fail("duplicate source_path in index")
    kept = 0
    drops = {"zero_residual_reexport": 0, "mostly_invalid": 0}
    hist = [0] * 256
    for r in rows:
        lp = os.path.join(data_root, "downloads", DATASET_ID, r["path"])
        if os.path.getsize(lp) != int(r["size_bytes"]):
            fail(f"size mismatch {r['path']}")
        out, nfr, npts, n_inv, vmax = derive(lp)
        n = len(out)
        if vmax <= 0:
            reason = "zero_residual_reexport"
        elif n_inv >= 0.8 * n:
            reason = "mostly_invalid"
        else:
            reason = None
        e = by_src.get(r["path"])
        if reason:
            drops[reason] += 1
            if e is not None:
                fail(f"{r['path']} should be dropped ({reason}) but is indexed")
            continue
        if e is None:
            fail(f"{r['path']} missing from index")
        kept += 1
        sp = os.path.join(data_root, e["sample_path"])
        with open(sp, "rb") as fh:
            got = fh.read()
        if got != bytes(out):
            fail(f"sample bytes differ for {r['path']}")
        cnt = [0] * 256
        for v in out:
            cnt[v] += 1
        for i in range(256):
            hist[i] += cnt[i]
        distinct = sum(1 for c in cnt if c)
        if distinct < 3:
            fail(f"degenerate sample {sp}: {distinct} distinct values")
        if max(cnt) >= 0.8 * n:
            fail(f"fill >= 80% in {sp}")
        expect = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "sample_shape": [nfr, npts], "frames": nfr, "point_slots": npts,
            "invalid_count": n_inv, "distinct_values": distinct,
            "min": min(out), "max": max(out), "source_sha256": r["sha256"],
            "sha256": hashlib.sha256(out).hexdigest(),
        }
        for k, v in expect.items():
            if e.get(k) != v:
                fail(f"index field {k}={e.get(k)!r} expected {v!r} for {r['path']}")
        if not e["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"bad sample_path {e['sample_path']}")
    if kept != len(index):
        fail(f"index has {len(index)} rows, re-derived {kept}")
    sdir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(sdir))
    want = sorted(os.path.basename(e["sample_path"]) for e in index)
    if on_disk != want:
        fail("sample directory contents differ from index")
    total = sum(e["sample_size_bytes"] for e in index)
    vals = sorted(e["value_count"] for e in index)
    median = vals[len(vals) // 2]
    if total < 100_000 or median < 1000:
        fail(f"below floor total={total} median={median}")
    if sum(1 for c in hist if c) < 50:
        fail("fewer than 50 distinct residual bytes overall")
    if hist[255] >= 0.8 * total:
        fail("255 share >= 80% overall")
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(index) or ser[0]["total_size_bytes"] != total:
        fail(f"manifest totals {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(index)}/{total}")
    print(f"verify ok samples={len(index)} total_bytes={total} median={median} "
          f"drops={drops} invalid_share={hist[255] / total:.4f} "
          f"distinct={sum(1 for c in hist if c)}")


if __name__ == "__main__":
    main()
