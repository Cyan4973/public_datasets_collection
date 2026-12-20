#!/usr/bin/env python3
"""Pure-stdlib ANDI-MS (netCDF classic CDF-1/CDF-2) reader for the
MTBLS14653 LECO Pegasus IV GC-TOFMS exports.

Only the pieces needed by this recipe are implemented:
  * the classic netCDF header (dims, global attributes, variables with their
    attributes, nc_type, vsize and begin offset);
  * fixed-size (non-record) variables of type SHORT/INT/FLOAT/DOUBLE;
  * the record section, which must hold exactly the two ANDI-MS point
    variables mass_values (NC_SHORT) and intensity_values (NC_INT), each
    padded to a 4-byte vsize (pad pair = file-wide 0x0000 or NC_FILL_SHORT 0x8001). Offsets, vsizes and the record stride are taken
    from the header of every file, never hard-coded.

Commands:
  selftest                         synthetic CDF-1/CDF-2 round trips + negative cases
  header FILE                      print the header as JSON (works on a prefix)
  validate FILE --run NAME         full strict decode + per-run statistics (JSON)
"""
import array
import json
import math
import struct
import sys

NC_DIMENSION = 0x0A
NC_VARIABLE = 0x0B
NC_ATTRIBUTE = 0x0C
TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 8}
TYPE_NAME = {1: "BYTE", 2: "CHAR", 3: "SHORT", 4: "INT", 5: "FLOAT", 6: "DOUBLE"}
TYPE_FMT = {1: "b", 3: "h", 4: "i", 5: "f", 6: "d"}

# Contract of this recipe's source files (checked per file).
EXPECTED_GLOBALS = {
    "experiment_type": "Centroided Mass Spectrum",
    "raw_data_mass_format": "Short",
    "raw_data_intensity_format": "Long",
    "test_ionization_mode": "Electron Impact",
}
MZ_MIN = 85
MZ_MAX = 500


class NeedMore(Exception):
    """Header extends beyond the supplied buffer."""


class FormatError(Exception):
    pass


PAD_ALLOWED = (0x0000, 0x8001)  # zero or NC_FILL_SHORT (-32767) after each NC_SHORT


def _pad4(n):
    return (n + 3) & ~3


class _Reader:
    def __init__(self, buf, version):
        self.buf = buf
        self.pos = 0
        self.version = version

    def take(self, n):
        if self.pos + n > len(self.buf):
            raise NeedMore(self.pos + n)
        b = self.buf[self.pos:self.pos + n]
        self.pos += n
        return b

    def i32(self):
        return struct.unpack(">i", self.take(4))[0]

    def u32(self):
        return struct.unpack(">I", self.take(4))[0]

    def offset(self):
        if self.version == 1:
            return struct.unpack(">i", self.take(4))[0]
        return struct.unpack(">q", self.take(8))[0]

    def name(self):
        n = self.i32()
        if n < 0 or n > 4096:
            raise FormatError(f"bad name length {n}")
        raw = self.take(_pad4(n))
        return raw[:n].decode("utf-8")

    def values(self, nc_type, nelems):
        if nc_type not in TYPE_SIZE:
            raise FormatError(f"bad nc_type {nc_type}")
        if nelems < 0:
            raise FormatError("negative nelems")
        raw = self.take(_pad4(nelems * TYPE_SIZE[nc_type]))[: nelems * TYPE_SIZE[nc_type]]
        if nc_type == 2:
            return raw.rstrip(b"\x00").decode("latin-1")
        vals = list(struct.unpack(">%d%s" % (nelems, TYPE_FMT[nc_type]), raw))
        return vals

    def att_list(self):
        tag = self.i32()
        n = self.i32()
        if tag == 0:
            if n != 0:
                raise FormatError("ABSENT attribute list with nonzero count")
            return {}
        if tag != NC_ATTRIBUTE:
            raise FormatError(f"expected NC_ATTRIBUTE tag, got {tag:#x}")
        out = {}
        for _ in range(n):
            nm = self.name()
            t = self.i32()
            ne = self.i32()
            out[nm] = (t, self.values(t, ne))
        return out


def parse_header(buf):
    if len(buf) < 8:
        raise NeedMore(8)
    if buf[:3] != b"CDF" or buf[3] not in (1, 2):
        raise FormatError(f"not a netCDF classic file (magic {bytes(buf[:4])!r})")
    r = _Reader(buf, buf[3])
    r.take(4)
    numrecs = r.u32()
    if numrecs == 0xFFFFFFFF:
        raise FormatError("streaming numrecs not supported")
    tag, n = r.i32(), r.i32()
    dims = []
    if tag == NC_DIMENSION:
        for _ in range(n):
            dims.append((r.name(), r.i32()))
    elif not (tag == 0 and n == 0):
        raise FormatError(f"bad dim_list tag {tag:#x}")
    gatts = r.att_list()
    tag, n = r.i32(), r.i32()
    variables = []
    if tag == NC_VARIABLE:
        for _ in range(n):
            nm = r.name()
            nd = r.i32()
            dimids = [r.i32() for _ in range(nd)]
            atts = r.att_list()
            t = r.i32()
            vsize = r.i32()
            begin = r.offset()
            if t not in TYPE_SIZE:
                raise FormatError(f"variable {nm}: bad nc_type {t}")
            for d in dimids:
                if d < 0 or d >= len(dims):
                    raise FormatError(f"variable {nm}: bad dimid {d}")
            variables.append({"name": nm, "dimids": dimids, "atts": atts, "type": t,
                              "vsize": vsize, "begin": begin})
    elif not (tag == 0 and n == 0):
        raise FormatError(f"bad var_list tag {tag:#x}")
    unlimited = [i for i, (_, ln) in enumerate(dims) if ln == 0]
    if len(unlimited) > 1:
        raise FormatError("more than one unlimited dimension")
    for v in variables:
        v["is_record"] = bool(v["dimids"]) and bool(unlimited) and v["dimids"][0] == unlimited[0]
        # Expected vsize from the shape (padded to 4 bytes).
        count = 1
        for k, d in enumerate(v["dimids"]):
            if v["is_record"] and k == 0:
                continue
            count *= dims[d][1]
        v["count"] = count
        v["expected_vsize"] = _pad4(count * TYPE_SIZE[v["type"]])
    return {"version": buf[3], "numrecs": numrecs, "dims": dims, "gatts": gatts,
            "vars": variables, "header_end": r.pos,
            "unlimited": unlimited[0] if unlimited else None}


def header_json(h):
    def att(a):
        return {k: (TYPE_NAME[t], v if not isinstance(v, list) or len(v) <= 8 else v[:8] + ["..."])
                for k, (t, v) in a.items()}
    return {
        "version": h["version"], "numrecs": h["numrecs"], "header_end": h["header_end"],
        "dims": h["dims"], "gatts": att(h["gatts"]),
        "vars": [{"name": v["name"], "dims": [h["dims"][d][0] for d in v["dimids"]],
                  "type": TYPE_NAME[v["type"]], "vsize": v["vsize"], "begin": v["begin"],
                  "is_record": v["is_record"], "atts": att(v["atts"])} for v in h["vars"]],
    }


def record_layout(h):
    """Return (recsize, rec_begin, {name: (offset_in_record, var)}) with checks."""
    recs = [v for v in h["vars"] if v["is_record"]]
    if not recs:
        raise FormatError("no record variables")
    for v in recs:
        if v["vsize"] != v["expected_vsize"]:
            raise FormatError(f"{v['name']}: vsize {v['vsize']} != padded {v['expected_vsize']}")
    recsize = sum(v["vsize"] for v in recs)
    rec_begin = recs[0]["begin"]
    layout = {}
    off = 0
    for v in recs:
        if v["begin"] != rec_begin + off:
            raise FormatError(f"{v['name']}: begin {v['begin']} != record start {rec_begin} + {off}")
        layout[v["name"]] = (off, v)
        off += v["vsize"]
    return recsize, rec_begin, layout


def read_fixed(data, h, name, n_expected=None):
    v = next((x for x in h["vars"] if x["name"] == name), None)
    if v is None:
        raise FormatError(f"variable {name} missing")
    if v["is_record"]:
        raise FormatError(f"variable {name} is a record variable")
    if v["type"] not in TYPE_FMT:
        raise FormatError(f"variable {name}: unsupported type")
    if v["vsize"] != v["expected_vsize"]:
        raise FormatError(f"{name}: vsize {v['vsize']} != {v['expected_vsize']}")
    n = v["count"]
    if n_expected is not None and n != n_expected:
        raise FormatError(f"{name}: {n} values, expected {n_expected}")
    size = n * TYPE_SIZE[v["type"]]
    if v["begin"] < h["header_end"] or v["begin"] + size > len(data):
        raise FormatError(f"{name}: data [{v['begin']}, +{size}) outside file")
    a = array.array(TYPE_FMT[v["type"]])
    a.frombytes(bytes(data[v["begin"]:v["begin"] + size]))
    if sys.byteorder == "little" and a.itemsize > 1:
        a.byteswap()
    return a


def _gstr(h, key):
    t, val = h["gatts"].get(key, (None, None))
    if t != 2:
        return None
    return val.strip()


def decode_run(data, check_contract=True):
    """Strictly decode one ANDI-MS run. Returns (intensity array('i') native,
    stats dict, point_count array). Raises FormatError on any violation."""
    h = parse_header(data)
    if check_contract:
        for k, want in EXPECTED_GLOBALS.items():
            got = _gstr(h, k)
            if got != want:
                raise FormatError(f"global {k}={got!r}, expected {want!r}")
    dimnames = {n: (i, ln) for i, (n, ln) in enumerate(h["dims"])}
    if "point_number" not in dimnames or h["unlimited"] != dimnames["point_number"][0]:
        raise FormatError("point_number is not the unlimited dimension")
    if "scan_number" not in dimnames:
        raise FormatError("scan_number dimension missing")
    nscan = dimnames["scan_number"][1]
    numrecs = h["numrecs"]
    recsize, rec_begin, layout = record_layout(h)
    if sorted(layout) != ["intensity_values", "mass_values"]:
        raise FormatError(f"record variables {sorted(layout)}, expected mass_values+intensity_values")
    m_off, mv = layout["mass_values"]
    i_off, iv = layout["intensity_values"]
    if mv["type"] != 3 or iv["type"] != 4 or mv["count"] != 1 or iv["count"] != 1:
        raise FormatError("mass_values must be scalar NC_SHORT and intensity_values scalar NC_INT per record")
    if recsize != 8 or mv["vsize"] != 4 or iv["vsize"] != 4:
        raise FormatError(f"unexpected record layout recsize={recsize}")
    for v in (mv, iv):
        sf = v["atts"].get("scale_factor")
        if sf is not None and (not isinstance(sf[1], list) or sf[1] != [1.0] and sf[1] != [1]):
            raise FormatError(f"{v['name']}: scale_factor {sf[1]!r} != 1")
    end = rec_begin + numrecs * recsize
    if end != len(data):
        raise FormatError(f"file size {len(data)} != record end {end}")
    fixed_end = max(x["begin"] + x["vsize"] for x in h["vars"] if not x["is_record"])
    if rec_begin < fixed_end:
        raise FormatError("record section overlaps fixed variables")

    point_count = read_fixed(data, h, "point_count", nscan)
    scan_index = read_fixed(data, h, "scan_index", nscan)
    times = read_fixed(data, h, "scan_acquisition_time", nscan)
    if sum(point_count) != numrecs:
        raise FormatError(f"sum(point_count)={sum(point_count)} != numrecs={numrecs}")
    acc = 0
    for k in range(nscan):
        if point_count[k] < 0 or scan_index[k] != acc:
            raise FormatError(f"scan {k}: scan_index {scan_index[k]} != cumulative {acc}")
        acc += point_count[k]
    for k in range(1, nscan):
        if not times[k] > times[k - 1]:
            raise FormatError(f"scan {k}: acquisition time not increasing")

    region = bytes(data[rec_begin:end])
    words = array.array("i")
    words.frombytes(region)
    if sys.byteorder == "little":
        words.byteswap()
    stride = recsize // 4
    intensity = words[i_off // 4::stride]
    mword = words[m_off // 4::stride]
    if len(intensity) != numrecs or len(mword) != numrecs:
        raise FormatError("record count mismatch")
    # mass word = BE short followed by 2 pad bytes. The pad pair must be one
    # file-wide constant: 0x0000 or the netCDF NC_SHORT default fill value
    # 0x8001 (-32767), which the LECO ChromaTOF exporter writes.
    mass = array.array("h", bytes(len(mword) * 2))
    pad0 = (mword[0] & 0xFFFF) if len(mword) else 0
    if pad0 not in PAD_ALLOWED:
        raise FormatError(f"mass_values pad 0x{pad0:04x} is neither 0x0000 nor NC_FILL_SHORT 0x8001")
    pad_bad = 0
    for k, w in enumerate(mword):
        if (w & 0xFFFF) != pad0:
            pad_bad += 1
        mass[k] = w >> 16
    if pad_bad:
        raise FormatError(f"{pad_bad} mass_values records have padding != 0x{pad0:04x}")
    # Per-scan mass checks.
    pos = 0
    for k in range(nscan):
        n = point_count[k]
        prev = MZ_MIN - 1
        for j in range(pos, pos + n):
            m = mass[j]
            if m <= prev or m > MZ_MAX:
                raise FormatError(f"scan {k}: mass {m} not strictly ascending within {MZ_MIN}..{MZ_MAX}")
            prev = m
        pos += n
    # Per-scan total_intensity must equal the sum of the scan's point intensities.
    tic = read_fixed(data, h, "total_intensity", nscan)
    pos = 0
    for k in range(nscan):
        n = point_count[k]
        s = sum(intensity[pos:pos + n])
        if s != tic[k]:  # exact: TIC values are integral doubles < 2**53
            raise FormatError(f"scan {k}: sum of intensities {s} != total_intensity {tic[k]}")
        pos += n
    flagged = 0
    if any(v["name"] == "flag_count" for v in h["vars"]):
        flagged = sum(read_fixed(data, h, "flag_count", nscan))
    imin = min(intensity)
    if imin < 1:
        raise FormatError(f"intensity minimum {imin} < 1")
    imax = max(intensity)
    above16 = sum(1 for x in intensity if x > 65535)
    above8 = sum(1 for x in intensity if x > 255)
    stats = {
        "cdf_version": h["version"], "numrecs": numrecs, "scans": nscan, "recsize": recsize,
        "record_begin": rec_begin, "mass_pad": f"0x{pad0:04x}", "intensity_offset": i_off, "mass_offset": m_off,
        "intensity_min": imin, "intensity_max": imax,
        "intensity_distinct": len(set(intensity)),
        "n_above_65535": above16, "n_above_255": above8,
        "mass_min": min(mass), "mass_max": max(mass),
        "time_first_s": times[0], "time_last_s": times[-1], "flag_count_total": flagged,
        "empty_scans": sum(1 for c in point_count if c == 0),
        "experiment_date_time_stamp": _gstr(h, "experiment_date_time_stamp"),
        "globals": {k: _gstr(h, k) for k in EXPECTED_GLOBALS},
    }
    return intensity, stats, point_count


# ---------------------------------------------------------------- self-test

def _w_name(s):
    b = s.encode()
    return struct.pack(">i", len(b)) + b + b"\x00" * (_pad4(len(b)) - len(b))


def _w_att(name, t, vals):
    if t == 2:
        raw = vals.encode()
        n = len(raw)
    else:
        raw = struct.pack(">%d%s" % (len(vals), TYPE_FMT[t]), *vals)
        n = len(vals)
    return _w_name(name) + struct.pack(">ii", t, n) + raw + b"\x00" * (_pad4(len(raw)) - len(raw))


def _w_attlist(atts):
    if not atts:
        return struct.pack(">ii", 0, 0)
    return struct.pack(">ii", NC_ATTRIBUTE, len(atts)) + b"".join(_w_att(*a) for a in atts)


def make_synthetic(scans, version=1, gl_override=None, bad_pad=False, extra_rec=False, swap_order=False,
                   pad=b"\x00\x00", mixed_pad=False):
    """scans: list of (time, [(mass, intensity), ...]). Builds an ANDI-like file."""
    nscan = len(scans)
    pc = [len(s[1]) for s in scans]
    si = [sum(pc[:k]) for k in range(nscan)]
    numrecs = sum(pc)
    gl = dict(EXPECTED_GLOBALS)
    gl.update(gl_override or {})
    dims = [("_2_byte_string", 2), ("scan_number", nscan), ("point_number", 0)]
    fixed = [("scan_acquisition_time", 6, [float(s[0]) for s in scans]),
             ("total_intensity", 6, [float(sum(i for _, i in s[1])) for s in scans]),
             ("scan_index", 4, si), ("point_count", 4, pc)]
    recvars = [("mass_values", 3, [("units", 2, "M/Z")]),
               ("intensity_values", 4, [("units", 2, "Arbitrary Intensity Units"),
                                        ("scale_factor", 6, [1.0])])]
    if swap_order:
        recvars.reverse()
    if extra_rec:
        recvars.append(("time_values", 5, []))
    offsz = 4 if version == 1 else 8

    def build(begins):
        out = b"CDF" + bytes([version]) + struct.pack(">I", numrecs)
        out += struct.pack(">ii", NC_DIMENSION, len(dims))
        for n, ln in dims:
            out += _w_name(n) + struct.pack(">i", ln)
        out += _w_attlist([(k, 2, v) for k, v in gl.items()])
        out += struct.pack(">ii", NC_VARIABLE, len(fixed) + len(recvars))
        k = 0
        for n, t, vals in fixed:
            out += _w_name(n) + struct.pack(">ii", 1, 1) + _w_attlist([])
            out += struct.pack(">ii", t, _pad4(nscan * TYPE_SIZE[t]))
            out += struct.pack(">i" if version == 1 else ">q", begins[k])
            k += 1
        for n, t, atts in recvars:
            out += _w_name(n) + struct.pack(">ii", 1, 2) + _w_attlist(atts)
            out += struct.pack(">ii", t, _pad4(TYPE_SIZE[t]))
            out += struct.pack(">i" if version == 1 else ">q", begins[k])
            k += 1
        return out

    hdr_len = len(build([0] * (len(fixed) + len(recvars))))
    begins = []
    pos = hdr_len
    for n, t, vals in fixed:
        begins.append(pos)
        pos += _pad4(nscan * TYPE_SIZE[t])
    for n, t, atts in recvars:
        begins.append(pos)
        pos += _pad4(TYPE_SIZE[t])
    out = bytearray(build(begins))
    assert len(out) == hdr_len and offsz
    for n, t, vals in fixed:
        raw = struct.pack(">%d%s" % (len(vals), TYPE_FMT[t]), *vals)
        out += raw + b"\x00" * (_pad4(len(raw)) - len(raw))
    rec_no = 0
    for _, pts in scans:
        for m, i in pts:
            rec_no += 1
            for n, t, atts in recvars:
                if n == "mass_values":
                    pp = b"\x01\x00" if bad_pad else pad
                    if mixed_pad and rec_no == 7:
                        pp = b"\x00\x00" if pad != b"\x00\x00" else b"\x80\x01"
                    out += struct.pack(">h", m) + pp
                elif n == "intensity_values":
                    out += struct.pack(">i", i)
                else:
                    out += struct.pack(">f", 0.0)
    return bytes(out)


def selftest():
    import random
    rng = random.Random(14653)
    scans = []
    t = 300.0
    for k in range(37):
        ms = sorted(rng.sample(range(MZ_MIN, MZ_MAX + 1), rng.randint(0 if k == 5 else 1, 60)))
        pts = [(m, rng.choice([1, 2, 77, 65535, 65536, 299224, 2**31 - 1, rng.randint(1, 5000)])) for m in ms]
        scans.append((t, pts))
        t += 0.05
    want = [i for _, pts in scans for _, i in pts]
    for version in (1, 2):
        data = make_synthetic(scans, version=version)
        h = parse_header(data)
        assert h["version"] == version
        inten, st, pc = decode_run(data)
        assert list(inten) == want, "intensity mismatch"
        assert st["recsize"] == 8 and st["intensity_offset"] == 4 and st["mass_offset"] == 0
        assert list(pc) == [len(p) for _, p in scans]
        le = inten.tobytes() if sys.byteorder == "little" else array.array("i", inten).byteswap()
        assert struct.unpack("<%di" % len(want), le) == tuple(want)
        # prefix parsing raises NeedMore, not garbage
        try:
            parse_header(data[:h["header_end"] - 3])
            raise AssertionError("prefix should need more")
        except NeedMore:
            pass
    # LECO-style NC_FILL_SHORT pad (0x8001) after every mass short is accepted
    inten, st, _ = decode_run(make_synthetic(scans, pad=b"\x80\x01"))
    assert list(inten) == want and st["mass_pad"] == "0x8001"
    inten, st, _ = decode_run(make_synthetic(scans, pad=b"\x80\x01", swap_order=True))
    assert list(inten) == want and st["mass_pad"] == "0x8001"
    # swapped record-variable order: offsets must come from the header
    inten, st, _ = decode_run(make_synthetic(scans, swap_order=True))
    assert list(inten) == want and st["intensity_offset"] == 0 and st["mass_offset"] == 4
    neg = {
        "bad_pad": dict(bad_pad=True),
        "mixed_pad_fill": dict(pad=b"\x80\x01", mixed_pad=True),
        "mixed_pad_zero": dict(mixed_pad=True),
        "extra_record_var": dict(extra_rec=True),
        "wrong_intensity_format": dict(gl_override={"raw_data_intensity_format": "Float"}),
        "wrong_ionization": dict(gl_override={"test_ionization_mode": "Chemical Ionization"}),
    }
    for label, kw in neg.items():
        try:
            decode_run(make_synthetic(scans, **kw))
            raise AssertionError(f"negative case {label} accepted")
        except FormatError:
            pass
    good = make_synthetic(scans)
    for label, d in {"truncated": good[:-1], "appended": good + b"\x00" * 8}.items():
        try:
            decode_run(d)
            raise AssertionError(f"negative case {label} accepted")
        except FormatError:
            pass
    bad = [(tt, [(m, 0 if j == 0 else i) for j, (m, i) in enumerate(p)]) for tt, p in scans]
    try:
        decode_run(make_synthetic(bad))
        raise AssertionError("zero intensity accepted")
    except FormatError:
        pass
    bad = [(tt, list(reversed(p))) if k == 3 else (tt, p) for k, (tt, p) in enumerate(scans)]
    try:
        decode_run(make_synthetic(bad))
        raise AssertionError("descending mass accepted")
    except FormatError:
        pass
    # corrupt one intensity word in place: the per-scan TIC check must catch it
    d = bytearray(good)
    h = parse_header(bytes(d))
    _, rb, lay = record_layout(h)
    p = rb + 8 * 10 + lay["intensity_values"][0]
    d[p:p + 4] = struct.pack(">i", struct.unpack(">i", d[p:p + 4])[0] - 1)
    try:
        decode_run(bytes(d))
        raise AssertionError("TIC mismatch accepted")
    except FormatError:
        pass
    print("andi_cdf selftest ok (CDF-1 and CDF-2, padded NC_SHORT, 0x0000 and NC_FILL_SHORT pads, header-derived offsets, 11 negative cases)")


def main(argv):
    if len(argv) < 2:
        raise SystemExit(__doc__)
    cmd = argv[1]
    if cmd == "selftest":
        selftest()
    elif cmd == "header":
        with open(argv[2], "rb") as f:
            data = f.read()
        print(json.dumps(header_json(parse_header(data)), indent=1))
    elif cmd == "validate":
        path = argv[2]
        with open(path, "rb") as f:
            data = f.read()
        _, st, _ = decode_run(data)
        print(json.dumps(st, sort_keys=True))
    else:
        raise SystemExit(__doc__)


if __name__ == "__main__":
    main(sys.argv)
