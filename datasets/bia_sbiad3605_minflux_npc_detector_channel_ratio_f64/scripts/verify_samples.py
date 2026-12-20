"""Independent verification of the S-BIAD3605 dcr samples.

Does not import mat5/schema/build code: it decodes the fetched MAT v5 header
fragments with its own tag reader, locates the itr struct field 'dcr' and the
top-level variable 'vld' by name, checks the element chain is contiguous
(each element starts where the previous one ends), re-derives the
final-iteration dcr column offset, then re-filters vld == 1 from the fetched
bulk ranges and byte-compares every sample, the index and the manifest totals.

Usage: verify_samples.py <selection.tsv> <download_dir> <index.jsonl> <stats.json>
                         <manifest.toml> <data_root> <dataset_id> <series_id>
"""
import hashlib
import json
import math
import os
import struct
import sys
import tomllib

FIELDS = "itr tic loc lnc eco ecc efo efc sta cfr dcr ext gvy gvx eoy eox dmz lcy lcx lcz fbg".split()
TOPS = "sqi gri tim tid vld act dos sky".split()


def fail(msg):
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def tag(buf, pos):
    t, n = struct.unpack_from("<II", buf, pos)
    if t & 0xFFFF0000:
        return t & 0xFFFF, t >> 16, pos + 4, pos + 8
    return t, n, pos + 8, pos + 8 + ((n + 7) // 8) * 8


def matrix_head(buf):
    """Decode one miMATRIX header held entirely in buf (starting at 0)."""
    t, nbytes, p, _ = tag(buf, 0)
    if t != 14:
        fail(f"element type {t} is not miMATRIX")
    ft, fn, fp, p = tag(buf, p)
    cls = struct.unpack_from("<I", buf, fp)[0] & 0xFF
    dt, dn, dp, p = tag(buf, p)
    dims = list(struct.unpack_from(f"<{dn // 4}i", buf, dp))
    nt, nn, np_, p = tag(buf, p)
    name = buf[np_:np_ + nn].decode("latin-1")
    return {"nbytes": nbytes, "cls": cls, "dims": dims, "name": name, "rest": p}


def read_selection(path):
    lines = [ln.rstrip("\n").split("\t") for ln in open(path, encoding="utf-8") if ln.strip() and not ln.startswith("#")]
    head = lines[0]
    return [dict(zip(head, ln)) for ln in lines[1:]]


def derive(row, blob):
    size = int(row["file_size"])
    spec = [tuple(int(v) for v in s.split(":")) for s in row["hdr_spec"].split(",")]
    if len(spec) != 1 + (len(FIELDS) - 1) + len(TOPS):
        fail(f"{row['file_name']}: unexpected fragment count {len(spec)}")
    pieces, pos = [], 0
    for off, ln in spec:
        pieces.append((off, blob[pos:pos + ln]))
        pos += ln
    if pos != len(blob):
        fail("headers.bin length mismatch")
    head0 = pieces[0][1]
    if not head0.startswith(b"MATLAB 5.0 MAT-file") or head0[126:128] != b"IM":
        fail("bad MAT header")
    # itr struct header at 128
    st = matrix_head(head0[128:])
    if st["cls"] != 2 or st["name"] != "itr" or st["dims"] != [1, 1]:
        fail("first variable is not the 1x1 struct itr")
    lt, ln_, lp, p = tag(head0, 128 + st["rest"])
    flen = struct.unpack_from("<i", head0, lp)[0]
    nt, nn, np_, p = tag(head0, p)
    names = [head0[np_ + i:np_ + i + flen].split(b"\0")[0].decode() for i in range(0, nn, flen)]
    if names != FIELDS:
        fail(f"field names {names}")
    struct_end = 128 + 8 + st["nbytes"]
    # field element offsets: first field starts at p; the others are pinned fragment starts
    field_offs = [p] + [off for off, _ in pieces[1:len(FIELDS)]]
    field_bufs = [head0[p:]] + [b for _, b in pieces[1:len(FIELDS)]]
    n = k = None
    for i, (fo, fb) in enumerate(zip(field_offs, field_bufs)):
        h = matrix_head(fb)
        nxt = fo + 8 + h["nbytes"]
        expect_next = field_offs[i + 1] if i + 1 < len(field_offs) else struct_end
        if nxt != expect_next:
            fail(f"{row['file_name']}: field chain broken at {FIELDS[i]}")
        if i == 0:
            n, k = h["dims"][0], h["dims"][1]
        if FIELDS[i] == "dcr":
            if h["cls"] != 6 or h["dims"] != [n, k]:
                fail("dcr is not an N x K double")
            dtp, dnb, ddata, _ = tag(fb, h["rest"])
            if dtp != 9 or dnb != n * k * 8:
                fail("dcr data element is not miDOUBLE of N*K*8 bytes")
            dcr_last = fo + ddata + (k - 1) * n * 8
            if fo + len(fb) != fo + ddata:
                fail("dcr fragment does not end at its data start")
        if FIELDS[i] == "itr":
            dtp, dnb, ddata, _ = tag(fb, h["rest"])
            itr_last = fo + ddata + (k - 1) * n * 4
    # top-level chain after itr
    top_pieces = pieces[len(FIELDS):]
    pos = struct_end
    vld_off = None
    for name, (off, b) in zip(TOPS, top_pieces):
        if off != pos:
            fail(f"{row['file_name']}: top-level chain broken before {name}")
        h = matrix_head(b)
        if h["name"] != name or h["dims"] != [1, n]:
            fail(f"top-level {name}: got {h['name']} {h['dims']}")
        if name == "vld":
            dtp, dnb, ddata, _ = tag(b, h["rest"])
            if h["cls"] != 9 or dtp != 2 or dnb != n:
                fail("vld is not a 1 x N uint8")
            vld_off = off + ddata
        pos = off + 8 + h["nbytes"]
    if pos != size:
        fail(f"{row['file_name']}: element chain ends at {pos}, file size {size}")
    return n, k, itr_last, dcr_last, vld_off


def main():
    sel, dl, index_path, stats_path, manifest_path, data_root, dataset_id, series_id = sys.argv[1:9]
    rows = read_selection(sel)
    if len(rows) != 44:
        fail(f"selection has {len(rows)} rows, expected 44")
    index = [json.loads(ln) for ln in open(index_path, encoding="utf-8")]
    by_path = {r["sample_path"]: r for r in index}
    stats = json.load(open(stats_path, encoding="utf-8"))
    dropped = {d["file_name"] for d in stats.get("dropped", [])}
    seen, total_bytes, total_values, digests = 0, 0, 0, set()
    for row in rows:
        stem = row["file_name"][:-4]
        fdir = os.path.join(dl, "mat", stem)
        blob = open(os.path.join(fdir, "headers.bin"), "rb").read()
        if hashlib.sha256(blob).hexdigest() != row["hdr_sha256"]:
            fail(f"{stem}: headers.bin digest mismatch")
        n, k, itr_last, dcr_last, vld_off = derive(row, blob)
        if (n, k, itr_last, dcr_last, vld_off) != (int(row["n"]), int(row["k"]), int(row["itr_last_offset"]),
                                                    int(row["dcr_last_offset"]), int(row["vld_offset"])):
            fail(f"{stem}: independently derived offsets differ from the pin")
        if k not in (10, 11):
            fail(f"{stem}: K={k}")
        itr = open(os.path.join(fdir, "itr_last.i32le"), "rb").read()
        if len(itr) != 4 * n or any(v != 9 for v in struct.unpack(f"<{n}i", itr)):
            fail(f"{stem}: final iteration index is not 9 throughout")
        vld = open(os.path.join(fdir, "vld.u8"), "rb").read()
        dcr = open(os.path.join(fdir, "dcr_last.f64le"), "rb").read()
        if len(vld) != n or len(dcr) != 8 * n:
            fail(f"{stem}: bulk range lengths wrong")
        keep = bytearray()
        vals = []
        for i in range(n):
            flag = vld[i]
            if flag not in (0, 1):
                fail(f"{stem}: vld value {flag}")
            if flag == 1:
                chunk = dcr[8 * i:8 * i + 8]
                x = struct.unpack("<d", chunk)[0]
                if not (math.isfinite(x) and 0.0 <= x <= 1.0):
                    fail(f"{stem}: valid localization {i} has dcr {x!r}")
                keep += chunk
                vals.append(x)
        rel = os.path.join("samples", dataset_id, series_id, f"{row['treatment']}__{stem}.f64")
        if len(vals) < 1000:
            if row["file_name"] not in dropped:
                fail(f"{stem}: below 1,000 values but not documented as dropped")
            continue
        ir = by_path.get(rel)
        if ir is None:
            fail(f"{stem}: missing index row {rel}")
        sample = open(os.path.join(data_root, rel), "rb").read()
        if sample != bytes(keep):
            fail(f"{stem}: sample bytes differ from the independent re-derivation")
        distinct = len(set(vals))
        if distinct < 50 or max(vals) - min(vals) < 0.05:
            fail(f"{stem}: degenerate dcr series ({distinct} distinct, range {min(vals)}..{max(vals)})")
        want = {"dataset_id": dataset_id, "series_id": series_id, "numeric_kind": "float", "bit_width": 64,
                "float_format": "ieee754", "endianness": "little", "element_size_bytes": 8,
                "sample_size_bytes": len(sample), "value_count": len(vals), "n_valid": len(vals),
                "n_localizations": n, "k_columns": k, "min": min(vals), "max": max(vals),
                "distinct_values": distinct, "sha256": hashlib.sha256(sample).hexdigest(),
                "treatment": row["treatment"]}
        for key, v in want.items():
            if ir.get(key) != v:
                fail(f"{stem}: index field {key}={ir.get(key)!r} expected {v!r}")
        digests.add(want["sha256"])
        seen += 1
        total_bytes += len(sample)
        total_values += len(vals)
    if seen != len(index):
        fail(f"index has {len(index)} rows, verified {seen}")
    if len(digests) != seen:
        fail("duplicate sample payloads")
    m = tomllib.load(open(manifest_path, "rb"))
    series = [s for s in m["series"] if s["id"] == series_id]
    if len(series) != 1 or series[0]["role"] != "primary":
        fail("manifest primary series missing")
    if series[0]["sample_count"] != seen or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != realized {seen}/{total_bytes}")
    vc = sorted(r["value_count"] for r in index)
    median = vc[len(vc) // 2]
    if total_values < 10000 or median < 1000:
        fail("acceptance floor not met")
    actual_files = sorted(os.listdir(os.path.join(data_root, "samples", dataset_id, series_id)))
    if len(actual_files) != seen:
        fail("stray files in the sample directory")
    print(f"verify_ok samples={seen} values={total_values} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
