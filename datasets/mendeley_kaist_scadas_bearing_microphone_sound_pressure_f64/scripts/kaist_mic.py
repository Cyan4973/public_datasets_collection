#!/usr/bin/env python3
"""KAIST rotating-machine testbed (Mendeley ztmf3m7h5x v6): microphone sound pressure.

Subcommands (pure standard library):
  selftest
      Offline: build a synthetic outer zip (deflate + data descriptor) holding a
      synthetic inner zip of synthetic Simcenter-Testlab-style MAT v5 files and
      run the extract + decode + lattice path on it.
  extract-acoustic <prefix.bin> <out acoustic.zip> <api.json>
      Inflate the first outer-zip member (acoustic.zip) from the downloaded byte
      prefix and validate it: local header name/method/flags, exact end of the
      deflate stream, data descriptor (CRC-32, sizes), publisher size + sha256
      (from the API JSON and the pins below). Exit 3 on a semantically invalid
      payload.
  validate-inner <acoustic.zip>
      Check the inner zip: central directory, every member a .mat with a MAT v5
      header, CRC-32 of every member (zipfile testzip).
  build <acoustic.zip> <samples dir> <index jsonl> <stats json> <dataset_id> <series_id> <data_root>
      Decode every inner MAT file and write Signal.y_values.values unchanged
      as little-endian float64, one sample per file.
"""
import hashlib
import io
import json
import math
import os
import re
import struct
import sys
import zipfile
import zlib

# ---- pins -----------------------------------------------------------------
OUTER_MEMBER_SUFFIX = "/acoustic.zip"
OUTER_COMP_SIZE = 46636775
OUTER_UNCOMP_SIZE = 47205730
OUTER_CRC32 = 0xF4B1866B
OUTER_PREFIX_SIZE = 46636963  # 172-byte local header + deflate + 16-byte data descriptor
ACOUSTIC_SHA256 = "5dd1371ccec00729498e2d151df13593f6400fdced8895481ff6a8a945a5962f"
API_DOI = "10.17632/ztmf3m7h5x.6"

N_VALUES = 3072000           # 60 s at 51.2 kHz
INCREMENT = 1.953125e-05     # 1 / 51200 s
LSB = 1.0 / 40960.0          # 2.44140625e-05 Pa per code
K_LIMIT = 1 << 20            # sanity bound on |code|
# Data in Brief 48:109049, Table 2: the only acoustic recordings (all 0 Nm, 3010 RPM)
EXPECTED_STEMS = ["0Nm_BPFI_03", "0Nm_BPFI_10", "0Nm_BPFO_03", "0Nm_BPFO_10", "0Nm_Normal"]

MAT_TYPES = {1: "b", 2: "B", 3: "h", 4: "H", 5: "i", 6: "I", 7: "f", 9: "d", 12: "q", 13: "Q"}
MAT_SIZES = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8, 16: 1, 17: 2, 18: 4}


class Invalid(Exception):
    pass


# ---- MAT v5 recursive parser ----------------------------------------------
def _tag(buf, pos):
    """Return (type, nbytes, data_offset, total_element_size)."""
    if pos + 8 > len(buf):
        raise Invalid(f"truncated tag at {pos}")
    t, n = struct.unpack_from("<II", buf, pos)
    if t >> 16:  # small data element: 2-byte nbytes, 2-byte type, 4 data bytes
        return t & 0xFFFF, t >> 16, pos + 4, 8
    total = 8 + ((n + 7) // 8) * 8
    if pos + 8 + n > len(buf):
        raise Invalid(f"element at {pos} overruns buffer ({n} bytes)")
    return t, n, pos + 8, total


def _numeric(buf, t, off, n):
    if t not in MAT_TYPES:
        raise Invalid(f"unsupported numeric storage type {t}")
    sz = MAT_SIZES[t]
    if n % sz:
        raise Invalid("numeric payload not a multiple of element size")
    return list(struct.unpack_from("<%d%s" % (n // sz, MAT_TYPES[t]), buf, off))


def parse_matrix(buf, off, n):
    """Parse the body of an miMATRIX element (off = data start, n = nbytes)."""
    if n == 0:
        return {"cls": 0, "dims": (0, 0), "empty": True}
    end = off + n
    p = off
    t, m, d, tot = _tag(buf, p)
    if t != 6 or m != 8:
        raise Invalid("bad array flags subelement")
    flags = struct.unpack_from("<I", buf, d)[0]
    cls = flags & 0xFF
    complex_ = bool(flags & 0x0800)
    p += tot
    t, m, d, tot = _tag(buf, p)
    if t != 5:
        raise Invalid("bad dims subelement")
    dims = struct.unpack_from("<%di" % (m // 4), buf, d)
    p += tot
    t, m, d, tot = _tag(buf, p)
    if t != 1:
        raise Invalid("bad name subelement")
    name = bytes(buf[d:d + m]).decode("latin-1")
    p += tot
    node = {"cls": cls, "dims": dims, "name": name, "complex": complex_}
    count = 1
    for x in dims:
        count *= x
    if cls == 2:  # struct
        t, m, d, tot = _tag(buf, p)
        if t != 5 or m != 4:
            raise Invalid("bad field-name-length subelement")
        flen = struct.unpack_from("<i", buf, d)[0]
        p += tot
        t, m, d, tot = _tag(buf, p)
        if t != 1 or flen <= 0 or m % flen:
            raise Invalid("bad field-names subelement")
        fields = [bytes(buf[d + i * flen:d + (i + 1) * flen]).split(b"\0")[0].decode("latin-1")
                  for i in range(m // flen)]
        p += tot
        elems = []
        for _ in range(count):
            rec = {}
            for f in fields:
                t, m, d, tot = _tag(buf, p)
                if t != 14:
                    raise Invalid(f"struct field {f!r} is not miMATRIX (type {t})")
                rec[f] = parse_matrix(buf, d, m)
                p += tot
            elems.append(rec)
        node["fields"] = fields
        node["elems"] = elems
    elif cls == 1:  # cell
        items = []
        for _ in range(count):
            t, m, d, tot = _tag(buf, p)
            if t != 14:
                raise Invalid("cell item is not miMATRIX")
            items.append(parse_matrix(buf, d, m))
            p += tot
        node["items"] = items
    elif cls == 4:  # char
        t, m, d, tot = _tag(buf, p)
        raw = bytes(buf[d:d + m])
        if t == 16 or t == 1 or t == 2:
            node["text"] = raw.decode("utf-8", "replace")
        elif t in (4, 17):
            node["text"] = raw.decode("utf-16-le", "replace")
        else:
            node["text"] = repr(raw)
        p += tot
    elif cls in (6, 7, 8, 9, 10, 11, 12, 13, 14, 15):
        t, m, d, tot = _tag(buf, p)
        node["real_type"] = t
        node["real_off"] = d
        node["real_nbytes"] = m
        p += tot
        if complex_:
            p += _tag(buf, p)[3]
    else:  # sparse, object, function handle, ...: not needed, skipped by element size
        node["skipped"] = True
        return node
    if p > end:
        raise Invalid("matrix subelements overrun the element")
    return node


def parse_mat(buf):
    """Return (header_text, {name: node}, decompressed_buffers)."""
    if len(buf) < 128 or not bytes(buf[:10]) == b"MATLAB 5.0":
        raise Invalid("missing MAT v5 header")
    if bytes(buf[126:128]) != b"IM":
        raise Invalid("not a little-endian MAT file")
    header = bytes(buf[:116]).decode("latin-1").rstrip()
    out = {}
    p = 128
    while p < len(buf):
        if len(buf) - p < 8 and not any(buf[p:]):
            break  # tolerated zero padding after the last element
        t, n, d, tot = _tag(buf, p)
        if t == 15:  # miCOMPRESSED
            inner = zlib.decompress(bytes(buf[d:d + n]))
            it, im, idd, _ = _tag(inner, 0)
            if it != 14:
                raise Invalid("compressed element is not miMATRIX")
            node = parse_matrix(inner, idd, im)
            node["buf"] = inner
            p += 8 + n
        elif t == 14:
            node = parse_matrix(buf, d, n)
            node["buf"] = buf
            p += tot
        else:
            raise Invalid(f"unexpected top-level element type {t}")
        if node.get("name") in out:
            raise Invalid(f"duplicate variable {node.get('name')!r}")
        out[node.get("name")] = node
    return header, out


def scalar(node, buf):
    if node.get("empty") or "real_type" not in node:
        raise Invalid("expected numeric scalar")
    vals = _numeric(buf, node["real_type"], node["real_off"], node["real_nbytes"])
    if len(vals) != 1:
        raise Invalid("expected one value")
    return vals[0]


def collect_text(node, path, out):
    """Collect char leaves of a struct tree for documentation."""
    if node.get("cls") == 4:
        out[path] = node.get("text", "")
    elif node.get("cls") == 2:
        for i, rec in enumerate(node["elems"]):
            for f, sub in rec.items():
                collect_text(sub, f"{path}[{i}].{f}" if len(node["elems"]) > 1 else f"{path}.{f}", out)


def decode_signal(mat_bytes, n_expected=N_VALUES, increment=INCREMENT):
    """Return (values_bytes, info) for Signal.y_values.values; raise Invalid on any deviation."""
    header, variables = parse_mat(mat_bytes)
    if list(variables) != ["Signal"]:
        raise Invalid(f"expected exactly one variable 'Signal', got {list(variables)}")
    sig = variables["Signal"]
    buf = sig["buf"]
    if sig["cls"] != 2 or sig["dims"] != (1, 1):
        raise Invalid("Signal is not a 1x1 struct")
    if sig["fields"][:2] != ["x_values", "y_values"]:
        raise Invalid(f"unexpected Signal fields {sig['fields']}")
    rec = sig["elems"][0]
    xv = rec["x_values"]
    if xv["cls"] != 2:
        raise Invalid("x_values is not a struct")
    xr = xv["elems"][0]
    start = float(scalar(xr["start_value"], buf))
    inc = float(scalar(xr["increment"], buf))
    nvals = int(scalar(xr["number_of_values"], buf))
    if inc != increment or nvals != n_expected:
        raise Invalid(f"x_values increment/number_of_values {inc}/{nvals} != {increment}/{n_expected}")
    yv = rec["y_values"]
    if yv["cls"] != 2 or "values" not in yv["fields"]:
        raise Invalid("y_values is not a struct with 'values'")
    vals = yv["elems"][0]["values"]
    if vals.get("cls") != 6 or vals.get("complex"):
        raise Invalid("y_values.values is not a real double array")
    if tuple(vals["dims"]) not in ((n_expected, 1), (1, n_expected)):
        raise Invalid(f"y_values.values dims {vals['dims']}")
    if vals["real_type"] != 9 or vals["real_nbytes"] != 8 * n_expected:
        raise Invalid(f"y_values.values storage type {vals['real_type']} nbytes {vals['real_nbytes']} (need miDOUBLE)")
    data = bytes(buf[vals["real_off"]:vals["real_off"] + vals["real_nbytes"]])
    texts = {}
    collect_text(sig, "Signal", texts)
    info = {"mat_header": header, "x_start_value": start, "x_increment": inc,
            "x_number_of_values": nvals, "text_fields": texts}
    return data, info


def lattice_stats(data):
    """Check every value is k * (1/40960) exactly; return stats or raise Invalid."""
    n = len(data) // 8
    vals = struct.unpack("<%dd" % n, data)
    lsb = LSB
    kmin = kmax = None
    s = ss = 0.0
    for x in vals:
        if x != x or x in (math.inf, -math.inf):
            raise Invalid("non-finite value")
        k = round(x * 40960.0)
        if k * lsb != x:
            raise Invalid(f"value {x!r} is not on the 1/40960 Pa lattice")
        if kmin is None or k < kmin:
            kmin = k
        if kmax is None or k > kmax:
            kmax = k
        s += x
        ss += x * x
    if abs(kmin) > K_LIMIT or abs(kmax) > K_LIMIT:
        raise Invalid("code outside sanity range")
    mean = s / n
    return {"value_count": n, "min": min(vals), "max": max(vals), "k_min": kmin, "k_max": kmax,
            "mean": mean, "rms": math.sqrt(ss / n), "distinct": len(set(vals))}


# ---- outer zip prefix -> acoustic.zip ---------------------------------------
def extract_acoustic(prefix_path, out_path, comp_size=OUTER_COMP_SIZE, uncomp_size=OUTER_UNCOMP_SIZE,
                     crc_pin=OUTER_CRC32, sha_pin=ACOUSTIC_SHA256, prefix_size=OUTER_PREFIX_SIZE,
                     suffix=OUTER_MEMBER_SUFFIX):
    size = os.path.getsize(prefix_path)
    if size != prefix_size:
        raise Invalid(f"prefix size {size} != {prefix_size}")
    with open(prefix_path, "rb") as f:
        hdr = f.read(30)
        sig, _ver, flag, meth, _t, _d, _crc, _cs, _us, nl, el = struct.unpack("<IHHHHHIIIHH", hdr)
        if sig != 0x04034B50 or meth != 8 or not (flag & 0x08):
            raise Invalid("outer local header is not a deflated member with data descriptor")
        name = f.read(nl).decode("utf-8")
        f.read(el)
        if not name.endswith(suffix):
            raise Invalid(f"first outer member is {name!r}, expected *{suffix}")
        data_start = 30 + nl + el
        if data_start + comp_size + 16 != prefix_size:
            raise Invalid("outer member layout does not match the pinned prefix size")
        dec = zlib.decompressobj(-15)
        h = hashlib.sha256()
        crc = 0
        out_n = 0
        left = comp_size
        tmp = out_path + ".tmp"
        with open(tmp, "wb") as o:
            while left:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    raise Invalid("prefix truncated")
                left -= len(chunk)
                piece = dec.decompress(chunk)
                o.write(piece)
                h.update(piece)
                crc = zlib.crc32(piece, crc)
                out_n += len(piece)
            piece = dec.flush()
            o.write(piece)
            h.update(piece)
            crc = zlib.crc32(piece, crc)
            out_n += len(piece)
        if not dec.eof or dec.unused_data:
            os.remove(tmp)
            raise Invalid("deflate stream does not end exactly at the pinned compressed size")
        dd = f.read(16)
        dsig, dcrc, dcs, dus = struct.unpack("<IIII", dd)
        if dsig != 0x08074B50 or dcrc != crc_pin or dcs != comp_size or dus != uncomp_size:
            os.remove(tmp)
            raise Invalid("data descriptor mismatch")
    if out_n != uncomp_size or crc != crc_pin or h.hexdigest() != sha_pin:
        os.remove(tmp)
        raise Invalid(f"inflated acoustic.zip mismatch size={out_n} crc={crc:08x} sha256={h.hexdigest()}")
    os.replace(tmp, out_path)
    return {"member": name, "bytes": out_n, "crc32": f"{crc:08x}", "sha256": h.hexdigest()}


def check_api(api_path):
    with open(api_path, encoding="utf-8") as f:
        d = json.load(f)
    lic = d.get("data_licence") or {}
    if (d.get("doi") or {}).get("id") != API_DOI or d.get("version") != 6:
        raise Invalid("API JSON DOI/version mismatch")
    if lic.get("short_name") != "CC BY 4.0":
        raise Invalid(f"licence changed: {lic.get('short_name')!r}")
    files = {x.get("filename"): x for x in d.get("files", [])}
    a = files.get("acoustic.zip")
    if not a or a.get("size") != OUTER_UNCOMP_SIZE or \
            (a.get("content_details") or {}).get("sha256_hash") != ACOUSTIC_SHA256:
        raise Invalid("API acoustic.zip size/sha256 pin mismatch")


def mat_members(zf):
    names = []
    for zi in zf.infolist():
        if zi.filename.endswith("/"):
            continue
        base = zi.filename.rsplit("/", 1)[-1]
        if not base.lower().endswith(".mat"):
            raise Invalid(f"unexpected non-MAT member {zi.filename!r}")
        names.append(zi.filename)
    if not names:
        raise Invalid("no MAT members")
    stems = [n.rsplit("/", 1)[-1][:-4] for n in names]
    if len(set(stems)) != len(stems):
        raise Invalid("duplicate member stems")
    return sorted(names, key=lambda n: n.rsplit("/", 1)[-1])


def validate_inner(path):
    with zipfile.ZipFile(path) as zf:
        names = mat_members(zf)
        bad = zf.testzip()
        if bad:
            raise Invalid(f"CRC failure in inner member {bad}")
        for n in names:
            with zf.open(n) as f:
                if f.read(10) != b"MATLAB 5.0":
                    raise Invalid(f"{n} lacks a MAT v5 header")
    return names


# ---- build ------------------------------------------------------------------
def build(acoustic, samples_root, index_path, stats_path, dataset_id, series_id, data_root,
          n_expected=N_VALUES, increment=INCREMENT, expected_stems=EXPECTED_STEMS):
    out_dir = os.path.join(samples_root, series_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    rows, stats = [], []
    seen = set()
    with zipfile.ZipFile(acoustic) as zf:
        members = mat_members(zf)
        stems = sorted(n.rsplit("/", 1)[-1][:-4] for n in members)
        if expected_stems is not None and stems != sorted(expected_stems):
            raise Invalid(f"inner MAT members {stems} != documented acoustic files {sorted(expected_stems)}")
        for name in members:
            stem = name.rsplit("/", 1)[-1][:-4]
            mat = zf.read(name)  # CRC-checked by zipfile
            data, info = decode_signal(mat, n_expected, increment)
            st = lattice_stats(data)
            if st["distinct"] < 1000 or st["min"] == st["max"]:
                raise Invalid(f"{name}: degenerate series")
            digest = hashlib.sha256(data).hexdigest()
            if digest in seen:
                raise Invalid(f"{name}: duplicate payload")
            seen.add(digest)
            path = os.path.join(out_dir, stem + ".f64")
            with open(path, "wb") as o:
                o.write(data)
            rel = os.path.relpath(path, data_root)
            rows.append({
                "dataset_id": dataset_id, "series_id": series_id, "sample_path": rel,
                "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
                "endianness": "little", "element_size_bytes": 8, "sample_size_bytes": len(data),
                "value_count": st["value_count"], "min": st["min"], "max": st["max"],
                "source_member": name, "sha256": digest,
            })
            m = re.match(r"^(\d+)Nm_([A-Za-z]+)(?:_(\d+))?$", stem)
            stats.append({"member": name, "stem": stem,
                          "load_nm": int(m.group(1)) if m else None,
                          "condition": m.group(2) if m else None,
                          "severity": m.group(3) if m else None,
                          "mat_bytes": len(mat), **st, **info})
            print(f"{stem}: n={st['value_count']} min={st['min']} max={st['max']} rms={st['rms']:.4f} "
                  f"k=[{st['k_min']},{st['k_max']}] distinct={st['distinct']}")
    with open(index_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    total = sum(r["sample_size_bytes"] for r in rows)
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump({"sample_count": len(rows), "total_size_bytes": total, "files": stats}, f, indent=1)
    print(f"samples={len(rows)} total_bytes={total}")
    return rows


# ---- synthetic self-test ------------------------------------------------------
def _el(t, payload):
    n = len(payload)
    if 0 < n <= 4 and t != 14:
        return struct.pack("<HH", t, n) + payload + b"\0" * (4 - n)
    return struct.pack("<II", t, n) + payload + b"\0" * ((-n) % 8)


def _mx(cls, dims, name, body):
    return _el(14, _el(6, struct.pack("<II", cls, 0)) + _el(5, struct.pack("<%di" % len(dims), *dims))
               + _el(1, name.encode()) + body)


def _num(v, t=9, cls=6):
    return _mx(cls, (1, 1), "", _el(t, struct.pack("<" + MAT_TYPES[t], v)))


def _chr(s):
    return _mx(4, (1, len(s)), "", _el(16, s.encode()))


def _st(fields, values, name="", dims=(1, 1)):
    flen = 32
    names = b"".join(f.encode().ljust(flen, b"\0") for f in fields)
    return _mx(2, dims, name, _el(5, struct.pack("<i", flen)) + _el(1, names) + b"".join(values))


def synth_mat(codes, increment, n_stored=None, storage=9, compress=False):
    vals = [k * LSB for k in codes]
    ystore = struct.pack("<%dd" % len(vals), *vals) if storage == 9 else struct.pack("<%df" % len(vals), *vals)
    xq = _st(["label", "unit_transformation"], [_chr("s"), _st(["offset", "factor"], [_num(0, 2), _num(1, 2)])])
    xv = _st(["start_value", "increment", "number_of_values", "quantity"],
             [_num(3.3e-6), _num(increment), _num(n_stored or len(vals), 5, 6), xq])
    yv = _st(["values", "quantity"], [_mx(6, (len(vals), 1), "", _el(storage, ystore)), _chr("Pa")])
    fr = _st(["name", "type"], [_chr("Point1"), _st(["x"], [_mx(6, (0, 0), "", _el(9, b"")), _mx(6, (0, 0), "", _el(9, b""))], dims=(1, 2))])
    sig = _st(["x_values", "y_values", "function_record"], [xv, yv, fr], name="Signal")
    if compress:
        z = zlib.compress(sig)
        sig = struct.pack("<II", 15, len(z)) + z  # MATLAB does not pad miCOMPRESSED
    head = b"MATLAB 5.0 MAT-file, Platform: PCWIN, synthetic".ljust(116, b" ") + b"\0" * 8 + b"\x00\x01IM"
    return head + sig


def _outer_prefix(inner_bytes, member_name):
    comp = zlib.compressobj(6, zlib.DEFLATED, -15)
    c = comp.compress(inner_bytes) + comp.flush()
    name = member_name.encode()
    hdr = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x808, 8, 0, 0, 0, 0, 0, len(name), 0) + name
    crc = zlib.crc32(inner_bytes)
    dd = struct.pack("<IIII", 0x08074B50, crc, len(c), len(inner_bytes))
    return hdr + c + dd, len(c), crc


def selftest(tmpdir):
    import random
    rnd = random.Random(7)
    n = 4096
    inc = 1.0 / 2048
    os.makedirs(tmpdir, exist_ok=True)
    # inner zip with three synthetic MAT files (one stored with miCOMPRESSED)
    bio = io.BytesIO()
    expect = {}
    with zipfile.ZipFile(bio, "w", zipfile.ZIP_DEFLATED) as zf:
        for i, stem in enumerate(["0Nm_Normal", "0Nm_BPFI_03", "0Nm_BPFO_10"]):
            codes = [int(rnd.gauss(0, 15000)) for _ in range(n)]
            zf.writestr(stem + ".mat", synth_mat(codes, inc, compress=(i == 2)))
            expect[stem] = struct.pack("<%dd" % n, *[k * LSB for k in codes])
    inner = bio.getvalue()
    member = "Some Dataset Title/acoustic.zip"
    prefix, csize, crc = _outer_prefix(inner, member)
    pre = os.path.join(tmpdir, "prefix.bin")
    with open(pre, "wb") as f:
        f.write(prefix)
    acz = os.path.join(tmpdir, "acoustic.zip")
    extract_acoustic(pre, acz, csize, len(inner), crc, hashlib.sha256(inner).hexdigest(), len(prefix))
    assert open(acz, "rb").read() == inner
    # a truncated / wrong-pin prefix must be rejected
    try:
        extract_acoustic(pre, acz + "x", csize, len(inner), crc ^ 1, hashlib.sha256(inner).hexdigest(), len(prefix))
        raise AssertionError("bad CRC pin accepted")
    except Invalid:
        pass
    validate_inner(acz)
    samples = os.path.join(tmpdir, "samples")
    rows = build(acz, samples, os.path.join(tmpdir, "index", "samples.jsonl"),
                 os.path.join(tmpdir, "stats.json"), "ds", "ser", tmpdir, n, inc,
                 ["0Nm_Normal", "0Nm_BPFI_03", "0Nm_BPFO_10"])
    assert len(rows) == 3
    for stem, want in expect.items():
        got = open(os.path.join(samples, "ser", stem + ".f64"), "rb").read()
        assert got == want, stem
    # negative cases: single storage, off-lattice value, wrong length
    bad = [
        (synth_mat([1, 2, 3, 4] * 1024, inc, storage=7), "miSINGLE"),
        (synth_mat([1, 2, 3] * 1365 + [5], inc, n_stored=n + 1), "number_of_values"),
    ]
    for mat, label in bad:
        try:
            data, _ = decode_signal(mat, n, inc)
            raise AssertionError(f"accepted bad MAT ({label})")
        except Invalid:
            pass
    data, _ = decode_signal(synth_mat(list(range(n)), inc), n, inc)
    off = bytearray(data)
    off[8:16] = struct.pack("<d", 0.1 + 1e-9)
    try:
        lattice_stats(bytes(off))
        raise AssertionError("off-lattice value accepted")
    except Invalid:
        pass
    print("selftest ok")


def main(argv):
    try:
        cmd = argv[1]
        if cmd == "selftest":
            import tempfile
            with tempfile.TemporaryDirectory(prefix="kaist_mic_selftest_") as td:
                selftest(td)
        elif cmd == "extract-acoustic":
            check_api(argv[4])
            info = extract_acoustic(argv[2], argv[3])
            print("acoustic.zip ok", json.dumps(info))
        elif cmd == "validate-inner":
            names = validate_inner(argv[2])
            print(f"inner members={len(names)}: {', '.join(names)}")
        elif cmd == "build":
            build(*argv[2:8], data_root=argv[8])
        else:
            raise SystemExit(f"unknown command {cmd}")
    except Invalid as e:
        print(f"INVALID: {e}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
