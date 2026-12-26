"""uOttawa rolling-element bearing data (UORED-VAFCLS, Mendeley y2px5tg92h v5):
download validation/extraction, synthetic self-test and sample build.
Pure standard library.

Subcommands
  selftest
      Build a synthetic MAT v5 file (miCOMPRESSED '<stem>' n x 5 double plus a
      decoy variable) inside a hand-made zip (general-purpose flag bit 3 data
      descriptors, a foreign leading member), cut a byte suffix out of it and
      check that extract() recovers the member byte for byte, that the decoder
      returns column 2 exactly, and that malformed input is rejected.
  check-api <api.json> <members.tsv>
      DOI 10.17632/y2px5tg92h.5, version 5, CC BY 4.0, and the 60 pinned MAT
      file names / sizes / sha256 present in the API file list. Exit 2 on error.
  extract <suffix.bin> <suffix_offset> <zip_size> <members.tsv> <out_dir>
      The suffix holds zip bytes [suffix_offset, zip_size). Parse its EOCD and
      central directory, check them against members.tsv, then for every pinned
      member: local header, raw-deflate inflate (zlib wbits -15), data
      descriptor, CRC-32, size, publisher SHA-256, MAT v5 header; write
      <out_dir>/<filename>. Exit 3 on any payload problem.
  build <mat_dir> <members.tsv> <samples_dir> <index.jsonl> <stats.json>
        <dataset_id> <series_id> <data_root>
      Decode the single MAT variable (named like the file stem, 420000 x 5
      double) of every file and write its column 2 (PCB 130F20 microphone, V;
      bytes 3,360,000..6,720,000 of the column-major miDOUBLE real part)
      unchanged as little-endian float64.
"""
import array
import collections
import hashlib
import json
import math
import os
import struct
import sys
import zlib

DOI = "10.17632/y2px5tg92h.5"
VERSION = 5
N_ROWS = 420_000
N_COLS = 5
COL = 2  # 1-based MATLAB column: acoustic (microphone, V)
N_FILES = 60
MAT_DIR = "/3_MatLab_Raw_Data_Files (.mat)/"
FAULT = {"H": "healthy", "I": "inner_race_fault", "O": "outer_race_fault",
         "B": "ball_fault", "C": "cage_fault"}
STATE = {0: "healthy", 1: "developing_fault", 2: "faulty"}
# Common affine ADC lattice of column 2 fitted on 5 probe files (H/I/O/B/C):
# V = LAT_OFFSET + k * LAT_STEP (16-bit NI USB-6212 codes), exported rounded to
# 6 decimals; max probe residual 0.002 code, probe codes -1894..1772.
LAT_STEP = 0.0003287722591
LAT_OFFSET = 0.0000678838
LAT_TOL = 0.01      # max |code - round(code)|
CODE_LIMIT = 32768  # 16-bit ADC code range
# Two healthy recordings carry a large microphone DC offset (mean +1.707 V and
# +0.415 V; every other file has |mean| < 0.053 V); H_2_0 additionally drifts off
# the common lattice at codes ~4300..6200. They are a different (DC-biased mic)
# regime and are excluded by name; build confirms each still exceeds
# DC_EXCLUDE_MIN and that every emitted file stays within DC_LIMIT.
EXCLUDE = {"H_2_0": "mic DC offset ~+1.71 V, off the common lattice",
           "H_19_0": "mic DC offset ~+0.42 V"}
DC_LIMIT = 0.1          # max |mean| (V) of an emitted microphone column
DC_EXCLUDE_MIN = 0.25   # min |mean| (V) an excluded file must show
RPM_RANGE = (1500.0, 2500.0)  # row-0 speed marker; nominal 1750 rpm, probes 1720..2190

MI_SIZE = {1: 1, 2: 1, 3: 2, 4: 2, 5: 4, 6: 4, 7: 4, 9: 8, 12: 8, 13: 8}


class MatError(ValueError):
    pass


def die(msg, code=1):
    print(f"FATAL: {msg}", file=sys.stderr)
    sys.exit(code)


# ---------------------------------------------------------------- MAT v5 ----
def _pad8(n):
    return (n + 7) & ~7


def _tag(buf, off):
    """(type, nbytes, data_off, next_off) of the data element at off."""
    if off + 8 > len(buf):
        raise MatError(f"tag at {off} runs past end ({len(buf)})")
    t, n = struct.unpack_from("<II", buf, off)
    if t >> 16:  # small data element
        nb, t = t >> 16, t & 0xFFFF
        if nb > 4:
            raise MatError(f"bad small element at {off}")
        return t, nb, off + 4, off + 8
    end = off + 8 + n
    if end > len(buf):
        raise MatError(f"element at {off} (type {t}, {n} bytes) runs past end")
    return t, n, off + 8, off + 8 + _pad8(n)


def parse_header(buf):
    if len(buf) < 128 or not buf.startswith(b"MATLAB 5.0 MAT-file"):
        raise MatError("not a MAT v5 file")
    ver, endian = struct.unpack_from("<H2s", buf, 124)
    if endian != b"IM" or ver != 0x0100:
        raise MatError(f"unsupported MAT header version={ver:#x} endian={endian!r}")
    return buf[:116].rstrip(b" \x00").decode("latin-1")


def parse_matrix(m):
    t, _n, doff, end = _tag(m, 0)
    if t != 14:
        raise MatError(f"expected miMATRIX, got type {t}")
    ft, fn, fdo, p = _tag(m, doff)
    if ft != 6 or fn != 8:
        raise MatError("bad array-flags subelement")
    flags = struct.unpack_from("<I", m, fdo)[0]
    info = {"class_code": flags & 0xFF, "complex": bool(flags & 0x800)}
    dt, dn, ddo, p = _tag(m, p)
    if dt != 5 or dn % 4 or dn < 8:
        raise MatError("bad dimensions subelement")
    info["dims"] = list(struct.unpack_from(f"<{dn // 4}i", m, ddo))
    nt, nn, ndo, p = _tag(m, p)
    if nt not in (1, 2, 16):
        raise MatError("bad array-name subelement")
    info["name"] = bytes(m[ndo:ndo + nn]).decode("latin-1")
    if 6 <= info["class_code"] <= 15:
        rt, rn, rdo, p = _tag(m, p)
        if rt not in MI_SIZE or rn % MI_SIZE[rt]:
            raise MatError(f"bad real-part subelement of {info['name']!r}")
        info["data_type"] = rt
        info["data"] = bytes(m[rdo:rdo + rn])
        if _pad8(p) != _pad8(end):
            raise MatError(f"{info['name']!r}: trailing subelements (imaginary part?)")
    return info


def read_variables(buf):
    text = parse_header(buf)
    out = []
    off = 128
    while off < len(buf):
        t, n, doff, nxt = _tag(buf, off)
        if t == 15:
            d = zlib.decompressobj()
            m = d.decompress(buf[doff:doff + n])
            if not d.eof:
                raise MatError(f"truncated miCOMPRESSED stream at {off}")
            out.append(parse_matrix(m))
            off = doff + n
        elif t == 14:
            out.append(parse_matrix(buf[off:nxt]))
            off = nxt
        else:
            raise MatError(f"unexpected top-level element type {t} at {off}")
    if off != len(buf):
        raise MatError(f"top-level chain ends at {off}, file size {len(buf)}")
    return text, out


def get_columns(buf, name, n_rows=N_ROWS, n_cols=N_COLS):
    """(header_text, [LE float64 bytes of each column], variable names) of
    variable `name`, which must be a real double n_rows x n_cols miDOUBLE."""
    text, vs = read_variables(buf)
    names = [v["name"] for v in vs]
    hits = [v for v in vs if v["name"] == name]
    if len(hits) != 1:
        raise MatError(f"variable {name!r} found {len(hits)} times (have {names})")
    v = hits[0]
    if v["class_code"] != 6 or v["complex"]:
        raise MatError(f"{name!r}: class {v['class_code']} complex={v['complex']}, want real double")
    if v["dims"] != [n_rows, n_cols]:
        raise MatError(f"{name!r}: dims {v['dims']}, want [{n_rows}, {n_cols}]")
    if v["data_type"] != 9 or len(v["data"]) != 8 * n_rows * n_cols:
        raise MatError(f"{name!r}: data type {v['data_type']} / {len(v['data'])} bytes, "
                       f"want miDOUBLE {8 * n_rows * n_cols}")
    w = 8 * n_rows
    return text, [v["data"][w * c:w * (c + 1)] for c in range(n_cols)], names


def get_column(buf, name, n_rows=N_ROWS, n_cols=N_COLS, col=COL):
    """(header_text, LE float64 bytes of 1-based column `col`, variable names)
    of variable `name`, which must be a real double n_rows x n_cols miDOUBLE."""
    text, cols, names = get_columns(buf, name, n_rows, n_cols)
    return text, cols[col - 1], names


# ------------------------------------------------------------------ zip ----
class ZipError(ValueError):
    pass


def read_cd(suffix, base, zip_size):
    """Central-directory entries {name: dict} from a zip byte suffix starting at
    absolute offset `base` (the suffix must reach the end of the zip)."""
    if base + len(suffix) != zip_size:
        raise ZipError(f"suffix covers {base}..{base + len(suffix)}, zip size {zip_size}")
    i = suffix.rfind(b"PK\x05\x06", max(0, len(suffix) - 65557))
    if i < 0:
        raise ZipError("EOCD not found")
    _d, _dcd, _n1, n, cdsz, cdoff, _cl = struct.unpack_from("<HHHHIIH", suffix, i + 4)
    if cdoff == 0xFFFFFFFF or n == 0xFFFF:
        raise ZipError("zip64 not expected")
    if cdoff < base or cdoff + cdsz != base + i:
        raise ZipError(f"central directory {cdoff}+{cdsz} not inside suffix / not before EOCD")
    p = cdoff - base
    out = {}
    for _ in range(n):
        if suffix[p:p + 4] != b"PK\x01\x02":
            raise ZipError(f"bad central-directory signature at {base + p}")
        (_vm, _vn, fl, meth, _mt, _md, crc, cs, us, nl, el, cl, _dn, _ia, _ea,
         lho) = struct.unpack_from("<HHHHHHIIIHHHHHII", suffix, p + 4)
        name = suffix[p + 46:p + 46 + nl].decode("utf-8" if fl & 0x800 else "cp437")
        out[name] = {"flags": fl, "method": meth, "crc": crc, "csize": cs, "usize": us, "lho": lho}
        p += 46 + nl + el + cl
    if p != i:
        raise ZipError("central directory length mismatch")
    return out


def read_member(suffix, base, name, e):
    """Inflate one member (method 8) located inside the suffix; check the local
    header, CRC-32, sizes and the data descriptor."""
    p = e["lho"] - base
    if p < 0 or suffix[p:p + 4] != b"PK\x03\x04":
        raise ZipError(f"{name}: no local header at {e['lho']}")
    _ver, fl, meth, _t, _d, crc, cs, us, nl, el = struct.unpack_from("<HHHHHIIIHH", suffix, p + 4)
    lname = suffix[p + 30:p + 30 + nl].decode("utf-8" if fl & 0x800 else "cp437")
    if lname != name or meth != 8 or e["method"] != 8:
        raise ZipError(f"{name}: local header name/method mismatch ({lname!r}, {meth})")
    d0 = p + 30 + nl + el
    comp = suffix[d0:d0 + e["csize"]]
    if len(comp) != e["csize"]:
        raise ZipError(f"{name}: compressed data truncated")
    d = zlib.decompressobj(-15)
    raw = d.decompress(comp) + d.flush()
    if not d.eof or d.unused_data:
        raise ZipError(f"{name}: deflate stream does not end exactly at compressed size")
    if len(raw) != e["usize"] or zlib.crc32(raw) != e["crc"]:
        raise ZipError(f"{name}: size/CRC-32 mismatch after inflate")
    if fl & 0x08:
        q = d0 + e["csize"]
        dd = suffix[q:q + 16]
        if dd[:4] == b"PK\x07\x08":
            dd = dd[4:]
        if len(dd) < 12 or struct.unpack_from("<III", dd, 0) != (e["crc"], e["csize"], e["usize"]):
            raise ZipError(f"{name}: data descriptor disagrees with central directory")
    elif (crc, cs, us) != (e["crc"], e["csize"], e["usize"]):
        raise ZipError(f"{name}: local header disagrees with central directory")
    return raw


def load_members(path):
    rows = [ln.rstrip("\n").split("\t") for ln in open(path, encoding="utf-8")
            if ln.strip() and not ln.startswith("#")]
    head = rows[0]
    members = [dict(zip(head, r)) for r in rows[1:]]
    for m in members:
        for k in ("local_header_offset", "size", "compressed_size"):
            m[k] = int(m[k])
        m["crc32"] = int(m["crc32"], 16)
    if len(members) != N_FILES or len({m["filename"] for m in members}) != N_FILES:
        die(f"members.tsv must list {N_FILES} distinct files")
    return sorted(members, key=lambda m: m["filename"])


def parse_stem(stem):
    """(fault letter, bearing number, health state) from e.g. 'I_3_2'. Healthy
    recordings are state 0 of bearings 1-20; each faulty bearing has state 1
    (developing) and 2 (faulty)."""
    f, b, s = stem.split("_")
    b, s = int(b), int(s)
    if f not in FAULT or s not in STATE or not 1 <= b <= 20 or (f == "H") != (s == 0):
        raise ValueError(f"unexpected file label {stem}")
    return f, b, s


def extract(suffix_path, suffix_offset, zip_size, members_path, out_dir):
    members = load_members(members_path)
    suffix = open(suffix_path, "rb").read()
    try:
        cd = read_cd(suffix, int(suffix_offset), int(zip_size))
        mats = {n for n in cd if MAT_DIR in n and n.endswith(".mat")}
        if mats != {m["zip_member"] for m in members}:
            raise ZipError(f"MAT members differ from pin: {sorted(mats ^ {m['zip_member'] for m in members})[:5]}")
        os.makedirs(out_dir, exist_ok=True)
        for m in members:
            e = cd[m["zip_member"]]
            if (e["lho"], e["usize"], e["csize"], e["crc"]) != (
                    m["local_header_offset"], m["size"], m["compressed_size"], m["crc32"]):
                raise ZipError(f"{m['filename']}: central directory differs from pin")
            raw = read_member(suffix, int(suffix_offset), m["zip_member"], e)
            if hashlib.sha256(raw).hexdigest() != m["sha256"]:
                raise ZipError(f"{m['filename']}: SHA-256 differs from publisher hash")
            parse_header(raw)
            tmp = os.path.join(out_dir, m["filename"] + ".tmp")
            with open(tmp, "wb") as f:
                f.write(raw)
            os.replace(tmp, os.path.join(out_dir, m["filename"]))
            print(f"member ok {m['filename']} {len(raw)} B crc32+sha256 ok")
    except (ZipError, MatError, zlib.error, UnicodeDecodeError, struct.error) as ex:
        die(f"zip suffix invalid: {ex}", 3)
    print(f"extract ok: {len(members)} MAT members, {sum(m['size'] for m in members)} B")


def check_api(api_path, members_path):
    members = load_members(members_path)
    api = json.load(open(api_path, encoding="utf-8"))
    lic = api.get("data_licence") or {}
    if (api.get("doi") or {}).get("id") != DOI or api.get("version") != VERSION:
        die(f"API identity mismatch: doi={api.get('doi')} version={api.get('version')}", 2)
    if lic.get("short_name") != "CC BY 4.0" or "creativecommons.org/licenses/by/4.0" not in lic.get("url", ""):
        die(f"licence changed: {lic.get('short_name')} {lic.get('url')}", 2)
    files = {}
    for f in api.get("files", []):
        files.setdefault(f["filename"], []).append(f)
    for m in members:
        fl = files.get(m["filename"], [])
        cd = (fl[0] if len(fl) == 1 else {}).get("content_details") or {}
        if len(fl) != 1 or cd.get("size") != m["size"] or cd.get("sha256_hash") != m["sha256"]:
            die(f"API record for {m['filename']} differs from pinned size/sha256 (or is not unique)", 2)
    print(f"api ok: doi={DOI} version={VERSION} licence=CC BY 4.0, {len(api.get('files', []))} files listed, "
          f"{N_FILES} pinned MAT sizes and sha256 match")


# ------------------------------------------------------------- self-test ----
def _el(t, data, small_ok=True):
    if small_ok and len(data) <= 4:
        return struct.pack("<HH", t, len(data)) + data + b"\0" * (4 - len(data))
    return struct.pack("<II", t, len(data)) + data + b"\0" * (_pad8(len(data)) - len(data))


def _matrix(name, cls, dims, dtype, data, small_name=True):
    body = (_el(6, struct.pack("<II", cls, 0), False)
            + _el(5, struct.pack(f"<{len(dims)}i", *dims), False)
            + _el(1, name.encode(), small_name)
            + _el(dtype, data, False))
    return struct.pack("<II", 14, len(body)) + body


def _mat_file(elements):
    hdr = b"MATLAB 5.0 MAT-file Platform: nt, Created on: synthetic selftest"
    hdr = hdr.ljust(116, b" ") + b"\0" * 8 + struct.pack("<H", 0x0100) + b"IM"
    out = hdr
    for e, compress in elements:
        if compress:
            z = zlib.compress(e)
            out += struct.pack("<II", 15, len(z)) + z
        else:
            out += e
    return out


def _zip_dd(entries):
    """Hand-made zip: flag 0x808 (data descriptor + UTF-8), deflate, like the
    Mendeley zip cache. Returns (bytes, {name: local header offset})."""
    out, cd, offs = b"", b"", {}
    for name, data in entries:
        nb = name.encode("utf-8")
        c = zlib.compressobj(6, zlib.DEFLATED, -15)
        comp = c.compress(data) + c.flush()
        crc = zlib.crc32(data)
        offs[name] = len(out)
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0x808, 8, 0, 0, crc, len(comp),
                          len(data), len(nb), 0, 0, 0, 0, 0, len(out)) + nb
        out += struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x808, 8, 0, 0, 0, 0, 0, len(nb), 0) + nb
        out += comp + struct.pack("<IIII", 0x08074B50, crc, len(comp), len(data))
    eocd = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(entries), len(entries), len(cd), len(out), 0)
    return out + cd + eocd, offs


def selftest():
    n = 1003
    stem = "I_3_2"
    acc = [0.032232 * ((i * 37) % 301 - 150) for i in range(n)]
    mic = [round(LAT_OFFSET + LAT_STEP * ((i * 7919) % 997 - 498), 6) for i in range(n)]
    rpm = [1750.0] + [0.0] * (n - 1)
    load = [400.0] + [0.0] * (n - 1)
    temp = [round(20 + 0.0067 * ((i * 13) % 211), 6) for i in range(n)]
    data = struct.pack(f"<{5 * n}d", *(acc + mic + rpm + load + temp))
    mat = _mat_file([
        (_matrix("decoy", 6, [1, 1], 9, struct.pack("<d", 1.5)), False),
        (_matrix(stem, 6, [n, 5], 9, data), True),
    ])
    name = "Root – Vibr" + MAT_DIR + "2_Inner_Race_Faults/I_3_2.mat"
    z, offs = _zip_dd([("Root – Vibr/2_Excel_Raw_Data_Files (.xlsx)/x.xlsx", b"1,2,3\n" * 5000), (name, mat)])
    base = offs[name] - 7  # suffix starts mid-way into the foreign member's descriptor
    suffix = z[base:]
    cd = read_cd(suffix, base, len(z))
    raw = read_member(suffix, base, name, cd[name])
    assert raw == mat, "zip suffix member round-trip failed"
    text, cols, names = get_columns(raw, stem, n, 5)
    assert names == ["decoy", stem] and text.startswith("MATLAB 5.0 MAT-file")
    assert cols[COL - 1] == struct.pack(f"<{n}d", *mic), "column 2 slice wrong"
    assert get_column(raw, stem, n, 5, 1)[1] == struct.pack(f"<{n}d", *acc)
    assert check_markers(cols[2], cols[3], "I", n) == (1750.0, 400.0)
    codes = lattice_codes(mic)
    assert min(codes) == -498 and max(codes) == 498
    for label, (r, ld, f) in {"rpm_twice": ([1750.0, 1750.0] + [0.0] * (n - 2), load, "I"),
                              "rpm_range": ([3000.0] + [0.0] * (n - 1), load, "I"),
                              "ball_loaded": (rpm, load, "B"),
                              "load_other": (rpm, [250.0] + [0.0] * (n - 1), "O")}.items():
        try:
            check_markers(struct.pack(f"<{n}d", *r), struct.pack(f"<{n}d", *ld), f, n)
        except ValueError:
            continue
        raise AssertionError(f"marker check accepted {label}")
    try:
        lattice_codes([mic[0] + LAT_STEP * 0.3])
        raise AssertionError("lattice check accepted an off-lattice value")
    except ValueError:
        pass
    bad_mats = {
        "duplicate": _mat_file([(_matrix(stem, 6, [n, 5], 9, data), True)] * 2),
        "single": _mat_file([(_matrix(stem, 7, [n, 5], 7, data[:20 * n]), True)]),
        "int_typed": _mat_file([(_matrix(stem, 6, [n, 5], 5, data[:20 * n]), True)]),
        "dims": _mat_file([(_matrix(stem, 6, [5, n], 9, data), True)]),
        "rows": _mat_file([(_matrix(stem, 6, [n - 1, 5], 9, data[:-40]), True)]),
        "missing": _mat_file([(_matrix("other", 6, [n, 5], 9, data), True)]),
        "truncated": mat[:-50],
    }
    for label, buf in bad_mats.items():
        try:
            get_columns(buf, stem, n, 5)
        except MatError:
            continue
        raise AssertionError(f"decoder accepted malformed MAT: {label}")
    corrupt = bytearray(suffix)
    corrupt[offs[name] - base + 300] ^= 0xFF
    bad_zips = {"crc": bytes(corrupt), "short": suffix[:-30]}
    for label, buf in bad_zips.items():
        try:
            c2 = read_cd(buf, base, len(z))
            read_member(buf, base, name, c2[name])
        except (ZipError, zlib.error):
            continue
        raise AssertionError(f"zip reader accepted corrupt input: {label}")
    print("selftest ok: zip suffix with data descriptors -> MAT v5 (miCOMPRESSED + small tags) -> column 2; "
          "lattice + row-0 marker checks; 7 malformed MAT, 4 bad marker and 2 corrupt zip cases rejected")


# ---------------------------------------------------------------- build ----
def lattice_codes(vals):
    """Integer lattice codes of the distinct values; raises if any is off-lattice."""
    codes = []
    for v in set(vals):
        k = (v - LAT_OFFSET) / LAT_STEP
        if abs(k - round(k)) > LAT_TOL or abs(k) > CODE_LIMIT:
            raise ValueError(f"value {v!r} off the {LAT_STEP} V lattice (code {k:.4f})")
        codes.append(round(k))
    return codes


def check_markers(rpm_bytes, load_bytes, fault, n_rows=N_ROWS):
    """Columns 3 (speed, rpm) and 4 (load, N) carry one value in row 0 and zeros
    elsewhere. Speed must be in RPM_RANGE; load 400 N, except ball-fault runs,
    which the paper documents as unloaded (load 0)."""
    rpm = array.array("d"); rpm.frombytes(rpm_bytes)
    load = array.array("d"); load.frombytes(load_bytes)
    if any(rpm[1:]) or any(load[1:]) or len(rpm) != n_rows:
        raise ValueError("speed/load columns are not row-0 markers")
    if not RPM_RANGE[0] <= rpm[0] <= RPM_RANGE[1]:
        raise ValueError(f"speed marker {rpm[0]} outside {RPM_RANGE}")
    want = 0.0 if fault == "B" else 400.0
    if load[0] != want:
        raise ValueError(f"load marker {load[0]}, want {want} for fault {fault}")
    return rpm[0], load[0]


def build(mat_dir, members_path, samples_dir, index_path, stats_path, dataset_id, series_id, data_root):
    if sys.byteorder != "little":
        die("build assumes a little-endian host for array('d') statistics")
    members = load_members(members_path)
    out_dir = os.path.join(samples_dir, series_id)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(index_path), exist_ok=True)
    os.makedirs(os.path.dirname(stats_path), exist_ok=True)
    rows, seen, excluded = [], {}, []
    for m in members:
        stem = m["filename"][:-4]
        fault, bearing, state = parse_stem(stem)
        raw = open(os.path.join(mat_dir, m["filename"]), "rb").read()
        if hashlib.sha256(raw).hexdigest() != m["sha256"]:
            die(f"{stem}: SHA-256 mismatch")
        try:
            text, cols, names = get_columns(raw, stem)
            rpm, load = check_markers(cols[2], cols[3], fault)
        except (MatError, ValueError) as e:
            die(f"{stem}: {e}")
        if names != [stem]:
            die(f"{stem}: unexpected variables {names}")
        data = cols[COL - 1]
        vals = array.array("d")
        vals.frombytes(data)
        if not all(math.isfinite(v) for v in vals):
            die(f"{stem}: non-finite values")
        mean = math.fsum(vals) / len(vals)
        if stem in EXCLUDE:
            if abs(mean) < DC_EXCLUDE_MIN:
                die(f"{stem}: pinned as excluded ({EXCLUDE[stem]}) but mean is {mean:+.4f} V")
            excluded.append({"stem": stem, "mean_v": mean, "min": min(vals), "max": max(vals),
                             "reason": EXCLUDE[stem]})
            print(f"excluded {stem}: mean={mean:+.4f} V ({EXCLUDE[stem]})")
            continue
        if abs(mean) > DC_LIMIT:
            die(f"{stem}: microphone DC offset {mean:+.4f} V exceeds {DC_LIMIT} V")
        lo, hi = min(vals), max(vals)
        try:
            codes = lattice_codes(vals)
        except ValueError as e:
            die(f"{stem}: {e}")
        cnt = collections.Counter(vals)
        mode_frac = cnt.most_common(1)[0][1] / N_ROWS
        ext_frac = (cnt[lo] + cnt[hi]) / N_ROWS
        if len(cnt) < 100 or mode_frac >= 0.5:
            die(f"{stem}: degenerate microphone column ({len(cnt)} distinct, mode fraction {mode_frac:.3f})")
        if ext_frac > 0.001:
            die(f"{stem}: microphone looks clipped ({ext_frac:.4%} of values at min/max)")
        digest = hashlib.sha256(data).hexdigest()
        if digest in seen:
            die(f"{stem}: identical to {seen[digest]}")
        seen[digest] = stem
        rel = f"samples/{dataset_id}/{series_id}/{stem}.f64"
        with open(os.path.join(data_root, rel), "wb") as f:
            f.write(data)
        row = {
            "dataset_id": dataset_id, "series_id": series_id, "sample_path": rel,
            "numeric_kind": "float", "bit_width": 64, "float_format": "ieee754",
            "endianness": "little", "element_size_bytes": 8,
            "sample_size_bytes": len(data), "value_count": N_ROWS,
            "source_file": m["filename"], "zip_member": m["zip_member"],
            "source_sha256": m["sha256"], "mat_variable": stem, "mat_column": COL,
            "fault_type": FAULT[fault], "bearing": bearing, "health_state": STATE[state],
            "speed_marker_rpm": rpm, "load_marker_n": load,
            "sample_rate_hz": 42000, "duration_s": 10.0,
            "min": lo, "max": hi, "mean": mean, "distinct_values": len(cnt),
            "mode_fraction": round(mode_frac, 6),
            "lattice_code_min": min(codes), "lattice_code_max": max(codes),
            "sha256": digest,
        }
        rows.append(row)
        print(f"ok {stem}: min={lo:.6f} max={hi:.6f} distinct={len(cnt)} mode={mode_frac:.4f} "
              f"codes={min(codes)}..{max(codes)} rpm={rpm:g} load={load:g} ({text[:46]})")
    if sorted(e["stem"] for e in excluded) != sorted(EXCLUDE):
        die(f"excluded set {[e['stem'] for e in excluded]} differs from pinned {sorted(EXCLUDE)}")
    with open(index_path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {"dataset_id": dataset_id, "series_id": series_id, "sample_count": len(rows),
             "total_values": sum(r["value_count"] for r in rows),
             "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
             "min": min(r["min"] for r in rows), "max": max(r["max"] for r in rows),
             "max_mode_fraction": max(r["mode_fraction"] for r in rows),
             "min_distinct_values": min(r["distinct_values"] for r in rows),
             "max_distinct_values": max(r["distinct_values"] for r in rows),
             "excluded": excluded}
    with open(stats_path, "w", encoding="utf-8") as f:
        json.dump(stats, f, indent=1)
    print(f"build summary: {json.dumps(stats)}")


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "selftest":
        selftest()
    elif cmd == "check-api":
        check_api(*sys.argv[2:4])
    elif cmd == "extract":
        extract(*sys.argv[2:7])
    elif cmd == "build":
        build(*sys.argv[2:10])
    else:
        die(__doc__)


if __name__ == "__main__":
    main()
