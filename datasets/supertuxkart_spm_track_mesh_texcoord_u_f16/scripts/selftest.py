"""Synthetic self-tests for the recipe's parsers (run by build.sh and verify.sh)."""
import io
import os
import sys
import zipfile
import zlib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import dep5  # noqa: E402
import spm  # noqa: E402
import stkzip  # noqa: E402


def zip_selftest():
    buf = io.BytesIO()
    payload_d = spm.build_synthetic([[(0, [{"u": 1, "v": 2}] * 300, [0, 1, 2])]], [(b"t.png", b"")], 3)
    payload_s = b"Format: x\nLicense: CC0\n"
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(zipfile.ZipInfo("tracks/a/a.spm"), payload_d, compress_type=zipfile.ZIP_DEFLATED)
        zi = zipfile.ZipInfo("tracks/a/licenses.txt")
        zi.extra = b"\x99\x99\x04\x00abcd"  # local extra field the CD does not repeat
        z.writestr(zi, payload_s, compress_type=zipfile.ZIP_STORED)
    raw = buf.getvalue()
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        for info in z.infolist():
            e = {"name": info.filename, "method": info.compress_type, "crc": info.CRC,
                 "csize": info.compress_size, "usize": info.file_size, "offset": info.header_offset}
            slab = raw[e["offset"]:e["offset"] + 30 + len(e["name"]) + 1024 + e["csize"]]
            data = stkzip.extract(slab, e)
            assert data == z.read(info.filename)
            nl = int.from_bytes(slab[26:28], "little")
            el = int.from_bytes(slab[28:30], "little")
            if info.compress_type == zipfile.ZIP_STORED:
                assert el == 8  # local extra differs from the CD; must be read locally
            bad = bytearray(slab)
            bad[30 + nl + el + 3] ^= 0xFF  # corrupt the member payload
            try:
                stkzip.extract(bytes(bad), e)
            except (SystemExit, zlib.error):
                pass
            else:
                raise AssertionError("corrupted member accepted: %s" % e["name"])
    assert spm.parse_static(payload_d)["u"] == [1] * 300
    return True


if __name__ == "__main__":
    dep5.selftest()
    spm.selftest()
    zip_selftest()
    print("selftest ok: dep5, spm (8 flag combinations, u8/u16 indices, length checks), zip deflate+stored")
