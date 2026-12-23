"""Independent verifier for darts_selene_lrs_wfc_ey_spectrum_codes_i8.

Does not import cdf2.py or selene_wfc.py. It has its own CDF v2 walker that
first scans the file linearly, internal record by internal record (CDR to
GDR.eof), and only accepts VXR/VVR/VDR/ADR/AEDR offsets that land on a
scanned record boundary of the expected type. From that it re-derives the
keep rule for every pinned file, byte-compares every sample, checks
selection.tsv, the sample index, SHA256SUMS, degeneracy guards, floors and
the manifest totals.
"""

import argparse
import collections
import hashlib
import json
import os
import struct
import sys
import tomllib

DATASET_ID = "darts_selene_lrs_wfc_ey_spectrum_codes_i8"
SERIES_ID = "selene_lrs_wfc_ey_mode30_gain24_i8"
NBINS = 351
MODE, GAIN, PG_ERR = 30, 24, 32
LO, HI, FILL = -80, 80, -100
MIN_ROWS = 50
MAX_MODAL = 0.80
FREQ_SHA256 = "d77926a5425ffd9040b8c536f3fb8ab6c3a6b6ab444675c00e88574d9686b792"
SEL_COLS = ["day", "file", "decision", "ey_records", "missing_aux", "other_state",
            "postgap_error", "out_of_valid_range", "kept"]


class Bad(Exception):
    pass


class Unsupported(Bad):
    pass


def be(fmt, d, off):
    return struct.unpack_from(">" + fmt, d, off)


def scan(d):
    """Linear scan of internal records -> ({offset: (type, size)}, gdr)."""
    if d[:4] != b"\xcd\xf2\x60\x02":
        raise Bad("not CDF 2.6")
    if d[4:8] == b"\xcc\xcc\x00\x01":
        raise Unsupported("compressed CDF")
    if d[4:8] != b"\x00\x00\xff\xff":
        raise Bad("bad magic2")
    recs = {}
    off = 8
    size, typ = be("ii", d, off)
    if typ != 1:
        raise Bad("first record is not a CDR")
    gdr = be("i", d, 16)[0]
    if be("ii", d, gdr)[1] != 2:
        raise Bad("GDR")
    eof = be("i", d, gdr + 20)[0]
    if eof > len(d):
        raise Bad("eof past end")
    while off < eof:
        size, typ = be("ii", d, off)
        if size < 8 or off + size > eof:
            raise Bad(f"record at {off} size {size}")
        if typ in (10, 11, 13):
            raise Unsupported(f"compression record type {typ}")
        recs[off] = (typ, size)
        off += size
    if off != eof:
        raise Bad("records do not tile the file")
    return recs, gdr


def walk(d):
    recs, gdr = scan(d)

    def at(off, typ):
        if recs.get(off, (None,))[0] != typ:
            raise Bad(f"offset {off} is not a type-{typ} record")
        return recs[off][1]

    zhead, ahead = be("ii", d, gdr + 12)
    nz = be("i", d, gdr + 40)[0]
    vars_ = {}
    off = zhead
    while off:
        at(off, 8)
        nxt, dtype, maxrec, vxr, _, flags, _ = be("iiiiiii", d, off + 8)
        nelem, num = be("ii", d, off + 48)
        name = d[off + 64:off + 128].split(b"\0")[0].decode()
        nd = be("i", d, off + 128)[0]
        dims = list(be(f"{nd}i", d, off + 132))
        if flags & 4:
            raise Unsupported(f"{name} compressed")
        vars_[name] = dict(dtype=dtype, maxrec=maxrec, vxr=vxr, nelem=nelem, num=num, dims=dims)
        off = nxt
    if len(vars_) != nz:
        raise Bad("zVDR count")
    attrs = {}
    off = ahead
    while off:
        at(off, 4)
        nxt, _, _, anum = be("iiii", d, off + 8)
        zh = be("i", d, off + 36)[0]
        aname = d[off + 52:off + 116].split(b"\0")[0].decode()
        e = zh
        while e:
            at(e, 9)
            enext, _, dt, vnum, ne = be("iiiii", d, e + 8)
            raw = d[e + 48:e + 48 + ne * {1: 1, 11: 1, 12: 2, 44: 4, 31: 8, 51: 1}.get(dt, 0)]
            if dt == 51:
                val = raw.split(b"\0")[0].decode("latin-1")
            elif dt == 1:
                val = struct.unpack(f"{ne}b", raw)[0]
            elif dt == 44:
                val = struct.unpack(f"<{ne}f", raw)[0]
            else:
                val = None
            attrs[(aname, vnum)] = val
            e = enext
        off = nxt
    return d, vars_, attrs, at, recs


def var_records(w, name, recsize):
    d, vars_, _, at, recs = w
    v = vars_[name]
    out = {}
    stack = [v["vxr"]] if v["maxrec"] >= 0 else []
    seen = set()
    while stack:
        off = stack.pop()
        while off:
            if off in seen:
                raise Bad("VXR loop")
            seen.add(off)
            size = at(off, 6)
            nxt, n, used = be("iii", d, off + 8)
            for i in range(used):
                f = be("i", d, off + 20 + 4 * i)[0]
                l = be("i", d, off + 20 + 4 * n + 4 * i)[0]
                o = be("i", d, off + 20 + 8 * n + 4 * i)[0]
                if recs.get(o, (None,))[0] == 6:
                    at(o, 6)
                    stack.append(o)
                    continue
                vsize = at(o, 7)
                if vsize - 8 < (l - f + 1) * recsize:
                    raise Bad("short VVR")
                for r in range(f, min(l, v["maxrec"]) + 1):
                    if r in out:
                        raise Bad("duplicate record")
                    p = o + 8 + (r - f) * recsize
                    out[r] = d[p:p + recsize]
            off = nxt
    return out


def derive(data):
    """Return (kept rows bytes list, counts, decision)."""
    w = walk(data)
    _, vars_, attrs, _, _ = w
    exp = {"Ey": (1, [351]), "Mode": (11, []), "Gain": (11, []), "PostGap": (11, []),
           "Epoch": (31, []), "Frequency": (44, [351])}
    for k, (dt, dims) in exp.items():
        if k not in vars_ or vars_[k]["dtype"] != dt or vars_[k]["dims"] != dims:
            raise Bad(f"variable {k}")
    num = vars_["Ey"]["num"]
    if (attrs.get(("FILLVAL", num)), attrs.get(("VALIDMIN", num)),
            attrs.get(("VALIDMAX", num)), attrs.get(("UNITS", num))) != (FILL, LO, HI, "dB"):
        raise Bad("Ey attributes")
    fr = var_records(w, "Frequency", 4 * NBINS)
    if hashlib.sha256(fr.get(0, b"")).hexdigest() != FREQ_SHA256:
        raise Bad("Frequency grid")
    ey = var_records(w, "Ey", NBINS)
    md = {r: b[0] for r, b in var_records(w, "Mode", 1).items()}
    gn = {r: b[0] for r, b in var_records(w, "Gain", 1).items()}
    pg = {r: b[0] for r, b in var_records(w, "PostGap", 1).items()}
    ep = var_records(w, "Epoch", 8)
    c = collections.Counter()
    rows = []
    for r in sorted(ey):
        c["ey_records"] += 1
        if not (r in md and r in gn and r in pg and r in ep):
            c["missing_aux"] += 1
        elif (md[r], gn[r]) != (MODE, GAIN):
            c["other_state"] += 1
        elif pg[r] == PG_ERR:
            c["postgap_error"] += 1
        else:
            v = struct.unpack(f"{NBINS}b", ey[r])
            if min(v) < LO or max(v) > HI:
                c["out_of_valid_range"] += 1
            else:
                c["kept"] += 1
                rows.append(ey[r])
    if not rows:
        dec = "no_rows"
    elif len(rows) < MIN_ROWS:
        dec = "few_rows"
    else:
        blob = b"".join(rows)
        dec = "dominant_value" if max(collections.Counter(blob).values()) >= MAX_MODAL * len(blob) else "kept"
    return rows, c, dec


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", default=".data")
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest")
    a = ap.parse_args()
    dd = a.data_dir if os.path.isabs(a.data_dir) else os.path.join(a.repo_root, a.data_dir)
    dl = os.path.join(dd, "downloads", DATASET_ID)
    sdir = os.path.join(dd, "samples", DATASET_ID, SERIES_ID)
    errors = []

    def err(m):
        errors.append(m)
        if len(errors) < 30:
            print("ERROR", m)

    src = []
    with open(a.sources) as f:
        next(f)
        for line in f:
            dday, fn, sz = line.rstrip("\n").split("\t")
            src.append((dday, fn, int(sz)))
    sums = {}
    with open(os.path.join(dl, "SHA256SUMS")) as f:
        for line in f:
            h, p = line.split()
            sums[p] = h
    if len(sums) != len(src):
        err(f"SHA256SUMS has {len(sums)} entries, sources {len(src)}")
    validation = {}
    with open(os.path.join(dl, "validation.tsv")) as f:
        next(f)
        for line in f:
            parts = line.rstrip("\n").split("\t")
            validation[parts[1]] = parts[2]
    sel = {}
    with open(os.path.join(dd, "filtered", DATASET_ID, "selection.tsv")) as f:
        if f.readline().rstrip("\n").split("\t") != SEL_COLS:
            err("selection.tsv header")
        for line in f:
            parts = line.rstrip("\n").split("\t")
            sel[parts[1]] = parts
    index = {}
    with open(os.path.join(dd, "index", DATASET_ID, "samples.jsonl")) as f:
        for line in f:
            row = json.loads(line)
            if row["sample_path"] in index:
                err(f"duplicate index path {row['sample_path']}")
            index[row["sample_path"]] = row

    expected_paths = set()
    hist = collections.Counter()
    shas = collections.Counter()
    sizes = []
    for dday, fn, sz in src:
        full = os.path.join(dl, dday, fn)
        with open(full, "rb") as f:
            data = f.read()
        if len(data) != sz:
            err(f"{fn}: size {len(data)} != pinned {sz}")
        if sums.get(f"{dday}/{fn}") != hashlib.sha256(data).hexdigest():
            err(f"{fn}: sha256 differs from SHA256SUMS")
        try:
            rows, c, dec = derive(data)
        except Unsupported as e:
            rows, c, dec = [], collections.Counter(), "refused_cdf_feature"
            if validation.get(fn) != "skip":
                err(f"{fn}: refused ({e}) but validation says {validation.get(fn)}")
        want = [dday, fn, dec] + [str(c[k]) for k in SEL_COLS[3:]]
        if sel.get(fn) != want:
            err(f"{fn}: selection.tsv {sel.get(fn)} != re-derived {want}")
        if dec != "kept":
            continue
        stem = fn[len("LRS_WFC_V010_"):-len("0000.cdf")]
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/{stem}.i8"
        expected_paths.add(rel)
        blob = b"".join(rows)
        try:
            with open(os.path.join(dd, rel), "rb") as f:
                got = f.read()
        except FileNotFoundError:
            err(f"missing sample {rel}")
            continue
        if got != blob:
            err(f"{rel}: bytes differ from re-derived Ey rows")
            continue
        vals = struct.unpack(f"{len(blob)}b", blob)
        r = index.get(rel)
        want_row = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "int",
                    "bit_width": 8, "endianness": "little", "element_size_bytes": 1,
                    "sample_size_bytes": len(blob), "value_count": len(blob),
                    "rows": len(rows), "cols": NBINS, "source_file": f"{dday}/{fn}",
                    "min": min(vals), "max": max(vals),
                    "sha256": hashlib.sha256(blob).hexdigest()}
        if r is None or any(r.get(k) != v for k, v in want_row.items()):
            err(f"{rel}: index row mismatch")
        if min(vals) < LO or max(vals) > HI or FILL in vals:
            err(f"{rel}: value outside valid range")
        if len(set(vals)) < 10:
            err(f"{rel}: only {len(set(vals))} distinct values")
        hist.update(vals)
        shas[hashlib.sha256(blob).hexdigest()] += 1
        sizes.append(len(blob))

    if set(index) != expected_paths:
        err(f"index paths differ from expected kept samples ({len(index)} vs {len(expected_paths)})")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{n}" for n in os.listdir(sdir)}
    if on_disk != expected_paths:
        err(f"sample dir has {len(on_disk)} files, expected {len(expected_paths)}")
    dup = [h for h, n in shas.items() if n > 1]
    if dup:
        err(f"{len(dup)} duplicate sample contents")
    total = sum(sizes)
    sizes.sort()
    n = len(sizes)
    if n < 20:
        err(f"only {n} samples")
    if total < 10000 or (n and sizes[n // 2] < 1000):
        err("below acceptance floor")
    if total > 1_000_000_000:
        err("over 1 GB")
    if hist:
        mode_val, mode_n = hist.most_common(1)[0]
        share = mode_n / total
        print(f"global distinct {len(hist)} range {min(hist)}..{max(hist)} "
              f"modal {mode_val} share {share:.4f}")
        if len(hist) < 20 or share > 0.5:
            err("degenerate global distribution")
    if a.manifest:
        man = tomllib.load(open(a.manifest, "rb"))
        s = [x for x in man["series"] if x["id"] == SERIES_ID][0]
        if s["sample_count"] != n or s["total_size_bytes"] != total:
            err(f"manifest totals {s['sample_count']}/{s['total_size_bytes']} != realized {n}/{total}")
    print(f"samples {n} bytes {total} median {sizes[n // 2] if n else 0} "
          f"min {sizes[0] if n else 0} max {sizes[-1] if n else 0}")
    if errors:
        sys.exit(f"verify FAILED with {len(errors)} errors")
    print("verify OK")


if __name__ == "__main__":
    main()
