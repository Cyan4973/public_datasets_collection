"""Self-test of the ZIP range-fetch parser and the gyro text parsers on synthetic data.

Run by build.sh and verify.sh before touching real data.
"""
import io
import os
import random
import shutil
import struct
import sys
import tempfile
import zipfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import gyro_common as gc  # noqa: E402
import gyro_text  # noqa: E402
import members  # noqa: E402
import zipcd  # noqa: E402
import verify  # noqa: E402  (independent parser)


def lv(v):
    """Format like LabVIEW %.16E (exponent without leading zeros)."""
    mant, exp = ("%.16E" % v).split("E")
    return "%sE%+d" % (mant, int(exp))


def synth_gyro(rng, n, t0=3575308868.4271302):
    lines, expect = [], []
    for i in range(n):
        k = rng.choice([0, 0, -1, 1, 7, -13, 250, -301, rng.randint(-1500, 1500)])
        y = -(k * gc.STEP) if k else (-0.0 if rng.random() < 0.7 else 0.0)
        x = rng.randint(-900, 900) * gc.STEP
        z = rng.randint(-900, 900) * gc.STEP
        temp = 21.0 + rng.randint(0, 20) * 0.06
        lines.append("\t".join(lv(v) for v in (t0 + i * 0.0010028, x, y, z, temp)))
        expect.append(float(lv(y)))
    return ("\r\n".join(lines) + "\r\n").encode("ascii"), expect


def check(cond, msg):
    if not cond:
        raise SystemExit("SELFTEST FAILED: " + msg)


def expect_error(fn, exc, msg):
    try:
        fn()
    except exc:
        return
    raise SystemExit("SELFTEST FAILED: no error for " + msg)


def to_zip64(data):
    """Rewrite a classic zip's EOCD into zip64 form (zip64 EOCD + locator + sentinel EOCD)."""
    e = data.rfind(struct.pack("<I", zipcd.EOCD_SIG))
    (_s, _d, _cd, n_disk, n_total, cd_size, cd_off, _c) = struct.unpack_from("<IHHHHIIH", data, e)
    body = data[:e]
    z64_off = len(body)
    rec = struct.pack("<IQHHIIQQQQ", zipcd.Z64_EOCD_SIG, 44, 45, 45, 0, 0, n_disk, n_total, cd_size, cd_off)
    loc = struct.pack("<IIQI", zipcd.Z64_LOC_SIG, 0, z64_off, 1)
    eocd = struct.pack("<IHHHHIIH", zipcd.EOCD_SIG, 0, 0, 0xFFFF, 0xFFFF, 0xFFFFFFFF, 0xFFFFFFFF, 0)
    return body + rec + loc + eocd


def main():
    rng = random.Random(20261223)
    gyro_a, expect_a = synth_gyro(rng, 3000)
    gyro_b, expect_b = synth_gyro(rng, 1500)
    photo = bytes(rng.getrandbits(8) for _ in range(50000))
    names = ["20170504/Test 01/Pics/IMG_0001.JPG",
             "20170504/Test 01/Sensor Box Data/X/Negative/Run 01/Fast/Rate Gyroscopes.txt",
             "20170504/Test 01/Sensor Box Data/X/Positive/Run 02/Slow/Rate Gyroscopes.txt"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(zipfile.ZipInfo(names[0]), photo, compress_type=zipfile.ZIP_STORED)
        zi = zipfile.ZipInfo(names[1])
        zi.compress_type = zipfile.ZIP_DEFLATED
        zf.writestr(zi, gyro_a)
        # force_zip64 writes a 20-byte zip64 extra into the LOCAL header only
        with zf.open(zipfile.ZipInfo(names[2]), "w", force_zip64=True) as w:
            w.write(gyro_b)
    data = buf.getvalue()
    # zipfile deflates names[2] only if compress_type set on ZipInfo; it is stored, fine.
    infos = zipfile.ZipFile(io.BytesIO(data)).infolist()

    for variant, blob in (("classic", data), ("zip64", to_zip64(data))):
        for tail_len in (len(blob), len(blob) - 1000, 120):
            if tail_len == 120:
                expect_error(lambda: zipcd.parse_tail(blob[-120:], len(blob)), zipcd.ZipError,
                             "%s tail too short for the central directory" % variant)
                continue
            ents, info = zipcd.parse_tail(blob[-tail_len:], len(blob))
            check(info["zip64"] == (variant == "zip64"), "zip64 detection " + variant)
            check([e["name"] for e in ents] == names, "names " + variant)
            for e, zi in zip(ents, infos):
                check((e["crc32"], e["csize"], e["usize"], e["lh_off"], e["method"]) ==
                      (zi.CRC, zi.compress_size, zi.file_size, zi.header_offset, zi.compress_type),
                      "central entry fields " + e["name"])
                lh = blob[e["lh_off"]:e["lh_off"] + 30 + len(e["name_bytes"]) + 256 + e["csize"]]
                off = zipcd.local_data_offset(lh, e)
                out = zipcd.inflate_member(lh[off:off + e["csize"]], e)
                check(out == zipfile.ZipFile(io.BytesIO(data)).read(zi), "member bytes " + e["name"])
    ents, _ = zipcd.parse_tail(data, len(data))
    e2 = ents[2]
    lh = data[e2["lh_off"]:e2["lh_off"] + 30 + len(e2["name_bytes"]) + 256 + e2["csize"]]
    check(struct.unpack_from("<H", lh, 28)[0] == 20, "zip64 local extra present")
    expect_error(lambda: zipcd.local_data_offset(lh[:40], e2), zipcd.ZipError, "truncated local header")
    bad = dict(e2, name_bytes=b"x" + e2["name_bytes"][1:])
    expect_error(lambda: zipcd.local_data_offset(lh, bad), zipcd.ZipError, "local name mismatch")
    e1 = ents[1]
    lh1 = data[e1["lh_off"]:e1["lh_off"] + 30 + len(e1["name_bytes"]) + e1["csize"]]
    off1 = zipcd.local_data_offset(lh1, e1)
    raw1 = bytearray(lh1[off1:off1 + e1["csize"]])
    expect_error(lambda: zipcd.inflate_member(bytes(raw1), dict(e1, crc32=e1["crc32"] ^ 1)),
                 zipcd.ZipError, "CRC mismatch")
    expect_error(lambda: zipcd.inflate_member(bytes(raw1[:-5]), e1), zipcd.ZipError, "short deflate")
    corrupt = bytearray(data)
    corrupt[len(data) - 22 + 16] ^= 0x01  # cd offset in EOCD
    expect_error(lambda: zipcd.parse_tail(bytes(corrupt), len(corrupt)), zipcd.ZipError, "bad cd offset")

    # members.py validate: end-to-end on a temp zip_dir
    tmp = tempfile.mkdtemp(prefix="gyro_selftest_")
    try:
        os.makedirs(os.path.join(tmp, "gyro"))
        with open(os.path.join(tmp, "members.tsv"), "w") as f:
            f.write("\t".join(gc.MEMBERS_HEADER) + "\n")
            f.write("\t".join(map(str, ["negative_run01_fast", e1["lh_off"], e1["csize"], e1["usize"],
                                        e1["crc32"], e1["name"]])) + "\n")
        part = os.path.join(tmp, "gyro", "negative_run01_fast.deflate.part")
        with open(part, "wb") as f:
            f.write(data[e1["lh_off"]:e1["lh_off"] + 30 + len(e1["name_bytes"]) + 256 + e1["csize"]])
        members.validate(tmp, final=True)
        got = open(os.path.join(tmp, "gyro", "negative_run01_fast.deflate"), "rb").read()
        check(zlib.decompress(got, -15) == gyro_a, "validated member round trip")
        os.remove(os.path.join(tmp, "gyro", "negative_run01_fast.deflate"))
        with open(part, "wb") as f:  # corrupted part must be rejected and deleted
            f.write(data[e1["lh_off"]:e1["lh_off"] + 30 + len(e1["name_bytes"]) + e1["csize"] - 10])
        members.validate(tmp, final=False)
        check(not os.path.exists(part), "bad part deleted")
    finally:
        shutil.rmtree(tmp)

    # text parsers: build path and independent verify path, bit-exact
    for text, expect in ((gyro_a, expect_a), (gyro_b, expect_b)):
        p1 = gyro_text.parse_gyro_y(text)
        p2 = verify.parse_gyro_y_independent(text)
        pk = struct.pack("<%dd" % len(expect), *expect)
        check(struct.pack("<%dd" % len(p1), *p1) == pk, "build parser bit-exact")
        check(struct.pack("<%dd" % len(p2), *p2) == pk, "verify parser bit-exact")
    check(any(struct.pack("<d", v) == struct.pack("<d", -0.0) for v in gyro_text.parse_gyro_y(gyro_a)),
          "negative zero preserved")
    lines = gyro_a.split(b"\r\n")
    bad_cases = {
        "4 fields": b"\r\n".join([lines[0].rsplit(b"\t", 1)[0]] + lines[1:]),
        "off lattice": gyro_a.replace(lines[1], b"\t".join(lines[1].split(b"\t")[:2] + [lv(1.234e-4).encode()] + lines[1].split(b"\t")[3:]), 1),
        "short precision": gyro_a.replace(lines[2], b"\t".join(lines[2].split(b"\t")[:2] + [b"8.72665E-5"] + lines[2].split(b"\t")[3:]), 1),
        "time not increasing": gyro_a.replace(lines[3], b"\t".join([lines[2].split(b"\t")[0]] + lines[3].split(b"\t")[1:]), 1),
        "nan": gyro_a.replace(lines[4], b"\t".join(lines[4].split(b"\t")[:4] + [b"NaN"]), 1),
        "no final CRLF": gyro_a[:-2],
        "LF only": gyro_a.replace(b"\r\n", b"\n"),
    }
    for label, text in bad_cases.items():
        check(text != gyro_a, "bad case constructed: " + label)
        expect_error(lambda: gyro_text.parse_gyro_y(text), gyro_text.FormatError, "build parser: " + label)
        expect_error(lambda: verify.parse_gyro_y_independent(text), ValueError, "verify parser: " + label)
    print("selftest ok: zip classic/zip64/local-extra parse, member validation, gyro parsers bit-exact, "
          "%d malformed cases rejected" % len(bad_cases))


if __name__ == "__main__":
    main()
