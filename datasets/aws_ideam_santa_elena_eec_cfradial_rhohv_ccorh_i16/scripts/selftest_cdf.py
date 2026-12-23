"""Self-test for cdf_header.py / cfradial_pin.py on synthetic netCDF classic
files built by an independent writer (below). Runs before every download,
build and verify. Exits non-zero on any failure."""
import os
import random
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cdf_header as cdf  # noqa: E402
import cfradial_pin as pin  # noqa: E402

TYPES = {"byte": (1, "b", 1), "char": (2, None, 1), "short": (3, "h", 2), "int": (4, "i", 4),
         "float": (5, "f", 4), "double": (6, "d", 8)}


def pad4(b):
    return b + b"\x00" * ((4 - len(b) % 4) % 4)


def enc_name(s):
    b = s.encode()
    return struct.pack(">I", len(b)) + pad4(b)


def enc_attrs(attrs):
    if not attrs:
        return struct.pack(">II", 0, 0)
    out = struct.pack(">II", 12, len(attrs))
    for nm, (ty, val) in attrs:
        code, fmt, _ = TYPES[ty]
        if ty == "char":
            raw = val.encode()
            cnt = len(raw)
        else:
            raw = struct.pack(">%d%s" % (len(val), fmt), *val)
            cnt = len(val)
        out += enc_name(nm) + struct.pack(">II", code, cnt) + pad4(raw)
    return out


def write_cdf1(dims, gatts, variables):
    """variables: list of (name, dimnames, attrs, type, payload_bytes)."""
    dim_ids = {d: i for i, (d, _) in enumerate(dims)}

    def header(begins):
        h = b"CDF\x01" + struct.pack(">I", 0)
        h += struct.pack(">II", 10, len(dims)) + b"".join(enc_name(d) + struct.pack(">I", n) for d, n in dims)
        h += enc_attrs(gatts)
        h += struct.pack(">II", 11, len(variables))
        for (nm, dn, at, ty, payload), beg in zip(variables, begins):
            h += enc_name(nm) + struct.pack(">I", len(dn)) + b"".join(struct.pack(">I", dim_ids[d]) for d in dn)
            h += enc_attrs(at) + struct.pack(">III", TYPES[ty][0], len(pad4(payload)), beg)
        return h

    hlen = len(header([0] * len(variables)))
    begins, pos = [], hlen
    for v in variables:
        begins.append(pos)
        pos += len(pad4(v[4]))
    out = header(begins)
    assert len(out) == hlen
    for v in variables:
        out += pad4(v[4])
    return out


def make_file(nt, nr, fixed_angle=2.0, rho_type="short", pw=8e-7, rho_scale=1e-4, seed=1):
    rnd = random.Random(seed)
    f32 = lambda xs: struct.pack(">%df" % len(xs), *xs)  # noqa: E731
    dims = [("time", nt), ("range", nr), ("sweep", 1), ("frequency", 1), ("string_length_sm", 10),
            ("string_length_md", 25)]
    gatts = [("Conventions", ("char", "Cf/Radial instrument_parameters")), ("institution", ("char", "EEC")),
             ("source", ("char", "EDGE")), ("instrument_name", ("char", "9100SAN"))]
    sm = lambda s: s.encode().ljust(10, b"\x00")  # noqa: E731
    mom = lambda scale, units: [("units", ("char", units)), ("_FillValue", ("short", [-32768])),  # noqa: E731
                               ("scale_factor", ("float", [scale])), ("add_offset", ("float", [0.0]))]
    rho = [rnd.choice([3353, 3169, 3532, 9950, -32768 if rho_type == "x" else 1272]) for _ in range(nt * nr)]
    cco = [rnd.choice([35, 70, 105, 1023, -32768]) for _ in range(nt * nr)]
    self_rho = struct.pack(">%dh" % (nt * nr), *rho)
    self_cco = struct.pack(">%dh" % (nt * nr), *cco)
    variables = [
        ("volume_number", [], [("units", ("char", "1"))], "int", struct.pack(">i", 7)),
        ("time_coverage_start", ["string_length_md"], [], "char", b"2024-06-01T00:03:20Z".ljust(25, b"\x00")),
        ("time", ["time"], [], "double", struct.pack(">%dd" % nt, *[i * 0.01 for i in range(nt)])),
        ("azimuth", ["time"], [], "float", f32([i * 360.0 / nt for i in range(nt)])),
        ("elevation", ["time"], [], "float", f32([fixed_angle] * nt)),
        ("pulse_width", ["time"], [], "float", f32([pw] * nt)),
        ("prt", ["time"], [], "float", f32([1.0 / 900.0] * nt)),
        ("prt_ratio", ["time"], [], "float", f32([1.0] * nt)),
        ("n_samples", ["time"], [], "int", struct.pack(">%di" % nt, *[40] * nt)),
        ("prt_mode", ["sweep", "string_length_sm"], [], "char", sm("fixed")),
        ("polarization_mode", ["sweep", "string_length_sm"], [], "char", sm("hv_sim")),
        ("range", ["range"], [], "float", f32([62.5 + 125.0 * i for i in range(nr)])),
        ("sweep_mode", ["sweep", "string_length_sm"], [], "char", sm("ppi")),
        ("fixed_angle", ["sweep"], [], "float", f32([fixed_angle])),
        ("sweep_start_ray_index", ["sweep"], [], "int", struct.pack(">i", 0)),
        ("sweep_end_ray_index", ["sweep"], [], "int", struct.pack(">i", nt - 1)),
        ("DBZH", ["time", "range"], mom(0.01, "dBZ"), "short", b"\x00\x01" * (nt * nr)),
        ("RHOHV", ["time", "range"], mom(rho_scale, "1"), rho_type if rho_type != "x" else "short", self_rho),
        ("CCORH", ["time", "range"], mom(0.01, "dB"), "short", self_cco),
        ("HMC", ["time", "range"], mom(1.0, "1"), "short", b"\x00\x02" * (nt * nr)),
    ]
    return write_cdf1(dims, gatts, variables), self_rho, self_cco


def expect_fail(fn, what):
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(f"expected rejection: {what}")


def main():
    nt, nr = 360, 7
    old = (pin.N_TIME, pin.N_RANGE, pin.FILE_SIZE)
    pin.N_TIME, pin.N_RANGE = nt, nr
    try:
        buf, rho, cco = make_file(nt, nr)
        pin.FILE_SIZE = len(buf)
        h = cdf.parse_header(buf)
        assert h["version"] == 1 and dict(h["dims"])["time"] == nt
        info = pin.check_prefix(buf, len(buf))
        rb, rv = info["layout"]["RHOHV"]
        cb, cv = info["layout"]["CCORH"]
        assert buf[rb:rb + rv] == rho and buf[cb:cb + cv] == cco, "block offsets"
        assert info["time_coverage_start"] == "2024-06-01T00:03:20Z"
        # prefix-only parse (as download.sh does)
        assert pin.check_prefix(buf[:info["meta_len"]], len(buf))["layout"] == info["layout"]
        st = pin.check_block("CCORH", cco)
        assert st["fill"] == sum(1 for x in struct.unpack(">%dh" % (nt * nr), cco) if x == -32768)
        assert pin.check_block("RHOHV", rho)["distinct"] == 5
        # odd-length names/attrs exercise padding
        assert cdf.parse_header(write_cdf1([("abc", 3)], [("x", ("char", "12345"))],
                                           [("v", ["abc"], [("q", ("short", [1, 2, 3]))], "short",
                                             struct.pack(">3h", 1, 2, 3))]))["vars"]["v"]["attrs"]["q"] == (1, 2, 3)
        # rejections
        expect_fail(lambda: cdf.parse_header(b"CDF\x05" + buf[4:]), "bad magic")
        expect_fail(lambda: cdf.parse_header(buf[:200]), "truncated header")
        expect_fail(lambda: pin.check_prefix(buf[:info["meta_len"] - 4], len(buf)), "short prefix")
        expect_fail(lambda: pin.check_prefix(make_file(nt, nr, fixed_angle=4.0)[0], len(buf)), "fixed angle 4.0")
        expect_fail(lambda: pin.check_prefix(make_file(nt, nr, pw=4e-7)[0], len(buf)), "pulse width 0.4 us")
        expect_fail(lambda: pin.check_prefix(make_file(nt, nr, rho_scale=1e-3)[0], len(buf)), "scale factor")
        expect_fail(lambda: pin.check_prefix(buf, len(buf) + 2), "file size")
        bad = struct.pack(">%dh" % (nt * nr), *([10001] + [3000] * (nt * nr - 1)))
        expect_fail(lambda: pin.check_block("RHOHV", bad), "rhohv out of range")
        expect_fail(lambda: pin.check_block("CCORH", cco[:-2]), "short block")
        mutated = bytearray(buf)
        mutated[4 + 4 + 4] = 0x7F  # corrupt dim count
        expect_fail(lambda: cdf.parse_header(bytes(mutated)), "corrupt dim list")
    finally:
        pin.N_TIME, pin.N_RANGE, pin.FILE_SIZE = old
    print("selftest_cdf: ok")


if __name__ == "__main__":
    main()
