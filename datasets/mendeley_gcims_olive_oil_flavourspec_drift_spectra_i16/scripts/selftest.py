"""Self-test of both zip readers and both .mea decoders on synthetic input:
a small zip whose deflate members use data descriptors (flags 0x0808) like
the upstream archive, containing .mea runs with a cp1252 header (incl. the
micro sign), NUL terminator and int16 payload; plus malformed-input rejections."""
from __future__ import annotations

import random
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gcims_mea as M  # noqa: E402
import gcims_pins as P  # noqa: E402
import gcims_verify as V  # noqa: E402

ROWS, COLS, RIP = 7, 40, 15
P.CHUNKS, P.SAMPLES_PER_CHUNK = ROWS, COLS
P.EXPECTED_HEADER = dict(P.EXPECTED_HEADER, **{"Chunks count": f"{ROWS:010d}", "Chunk sample count": str(COLS)})
WINDOW = (10, 20)
P.RIP_WINDOW = WINDOW


def make_mea(fname: str, sample_no: int, seed: int, header_override: dict | None = None) -> tuple[bytes, bytes]:
    rng = random.Random(seed)
    vals = []
    for _ in range(ROWS):
        for j in range(COLS):
            v = 26 + rng.randint(-5, 5)
            if j == RIP:
                v = 2900 + rng.randint(-50, 50)
            elif j in (RIP - 1, RIP + 1):
                v = 1500 + rng.randint(-50, 50)
            elif j == 30:
                v = -150 + rng.randint(-20, 20)
            vals.append(v)
    payload = struct.pack(f"<{len(vals)}h", *vals)
    hdr = {
        "Chunks count": f"{ROWS:010d}", "Chunk averages": "6", "Chunk sample count": str(COLS),
        "Chunk sample rate": "150 [kHz]", "Chunk trigger duration": "150 [\u00b5s]",
        "Chunk trigger repetition": "21 [ms]", "Chunk voltrange": "10 [V]",
        "Class": '"manual/pos"', "Machine serial": '"OEM-100005"',
        "Timestamp": f'"{P.timestamp_from_fname(fname)}"', "OEM Software Version": '"01.02"',
        "Machine type": '"OEM Module"', "Sample": str(sample_no),
    }
    hdr.update(header_override or {})
    text = "".join(f"{k:<25}= {v}\n" for k, v in hdr.items())
    return text.encode("cp1252") + b"\x00" + payload, payload


def local_span(name: str, raw: bytes) -> tuple[bytes, int, int, int]:
    co = zlib.compressobj(6, zlib.DEFLATED, -15)
    comp = co.compress(raw) + co.flush()
    crc = zlib.crc32(raw) & 0xFFFFFFFF
    nb = name.encode("utf-8")
    hdr = struct.pack("<IHHHHHIIIHH", 0x04034B50, 20, 0x0808, 8, 0, 0, 0, 0, 0, len(nb), 0) + nb
    dd = struct.pack("<IIII", 0x08074B50, crc, len(comp), len(raw))
    return hdr + comp + dd, len(comp), len(raw), crc


def build_zip(members: list[tuple[str, bytes]]) -> tuple[bytes, list[dict]]:
    out, cd, info = bytearray(), bytearray(), []
    for name, raw in members:
        span, cs, us, crc = local_span(name, raw)
        off = len(out)
        out += span
        nb = name.encode("utf-8")
        cd += struct.pack("<IHHHHHHIIIHHHHHII", 0x02014B50, 20, 20, 0x0808, 8, 0, 0, crc, cs, us,
                          len(nb), 0, 0, 0, 0, 0, off) + nb
        info.append({"name": name, "offset": off, "span": len(span), "csize": cs, "usize": us, "crc": crc})
    cd_off = len(out)
    out += cd + struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, len(members), len(members), len(cd), cd_off, 0)
    return bytes(out), info


def expect_fail(label: str, fn) -> None:
    try:
        fn()
    except (M.MeaError, SystemExit, zipfile.BadZipFile, zlib.error, ValueError):
        return
    raise SystemExit(f"selftest: {label} was not rejected")


def main() -> None:
    f1, f2 = "151204_224012.mea", "151207_144657.mea"
    n1 = P.member_name("Italy", "O-017", f1)
    n2 = P.member_name("Greece", "O-034", f2)
    raw1, pay1 = make_mea(f1, 19, 1)
    raw2, pay2 = make_mea(f2, 8, 2)
    assert len(raw1) == len(raw2) + 1  # 2-digit vs 1-digit sample number, as upstream
    z, info = build_zip([(n1, raw1), (n2, raw2)])

    for (raw, pay, fname), inf in zip(((raw1, pay1, f1), (raw2, pay2, f2)), info):
        span = z[inf["offset"]:inf["offset"] + inf["span"]]
        got = M.read_member_span(span, inf["name"], inf["csize"], inf["usize"], inf["crc"])
        hdr, payload = M.decode_mea(got, P.HEADER_KEYS, P.EXPECTED_HEADER, ROWS, COLS, P.timestamp_from_fname(fname))
        assert payload == pay and got == raw
        st = M.matrix_stats(payload, COLS, WINDOW)
        assert st["rip_row_share"] == 1.0 and st["min"] < -100 and st["max"] > 2800, st
        stb = V.stats_b(payload)
        for k in ("value_count", "min", "max", "distinct", "mode_share", "n_abs_gt_255",
                  "n_negative", "sum", "rip_row_share", "median_row_max", "min_row_max"):
            assert st[k] == stb[k], (k, st[k], stb[k])
        assert V.decode_b(raw, fname) == pay

    # Reader B: zipfile on a sparse view mapping only the spans and the central directory.
    cd_off = info[-1]["offset"] + info[-1]["span"]
    regions = [(i["offset"], z[i["offset"]:i["offset"] + i["span"]]) for i in info] + [(cd_off, z[cd_off:])]
    zf = zipfile.ZipFile(V.SparseZip(len(z), regions))
    assert [zi.filename for zi in zf.infolist()] == [n1, n2]
    assert zf.read(n1) == raw1 and zf.read(n2) == raw2

    s1 = z[info[0]["offset"]:info[0]["offset"] + info[0]["span"]]
    i1 = info[0]
    args = (n1, i1["csize"], i1["usize"], i1["crc"])
    hdr_len = 30 + len(n1.encode())
    expect_fail("wrong pinned CRC", lambda: M.read_member_span(s1, n1, i1["csize"], i1["usize"], i1["crc"] ^ 1))
    corrupt = bytearray(s1)
    corrupt[hdr_len + 50] ^= 0x55
    expect_fail("corrupted deflate data", lambda: M.read_member_span(bytes(corrupt), *args))
    expect_fail("truncated span", lambda: M.read_member_span(s1[:-1], *args))
    expect_fail("trailing byte", lambda: M.read_member_span(s1 + b"\x00", *args))
    expect_fail("wrong member name", lambda: M.read_member_span(s1, n2, i1["csize"], i1["usize"], i1["crc"]))
    bad_flags = bytearray(s1)
    bad_flags[6:8] = struct.pack("<H", 0x0800)
    expect_fail("wrong flags", lambda: M.read_member_span(bytes(bad_flags), *args))
    bad_dd = bytearray(s1)
    bad_dd[-4:] = struct.pack("<I", i1["usize"] + 1)
    expect_fail("bad data descriptor", lambda: M.read_member_span(bytes(bad_dd), *args))
    sparse_bad = [(i1["offset"], bytes(corrupt))] + regions[1:]
    expect_fail("reader B corrupted member", lambda: zipfile.ZipFile(V.SparseZip(len(z), sparse_bad)).read(n1))

    ts = P.timestamp_from_fname(f1)

    def dec_a(raw):
        return M.decode_mea(raw, P.HEADER_KEYS, P.EXPECTED_HEADER, ROWS, COLS, ts)

    def dec_b(raw):
        return V.decode_b(raw, f1)

    bad_rate, _ = make_mea(f1, 19, 1, {"Chunk sample rate": "100 [kHz]"})
    bad_avg, _ = make_mea(f1, 19, 1, {"Chunk averages": "12"})
    bad_ts, _ = make_mea(f1, 19, 1, {"Timestamp": '"2015-12-04T22:40:23"'})
    # header lagging the file name by 1 s (as in the real Italy/O-024 run) is accepted
    lag_ts, lag_pay = make_mea(f1, 19, 1, {"Timestamp": '"2015-12-04T22:40:13"'})
    assert dec_a(lag_ts)[1] == lag_pay and dec_b(lag_ts) == lag_pay, "1 s timestamp lag rejected"
    bad_geom, _ = make_mea(f1, 19, 1, {"Chunks count": f"{ROWS + 1:010d}"})
    keys_reordered = raw1.replace(b"Class    ", b"Klass    ", 1)
    for label, raw in (("short payload", raw1[:-1]), ("long payload", raw1 + b"\x00\x00"),
                       ("no NUL", raw1.replace(b"\x00", b"\x01")), ("sample rate", bad_rate),
                       ("averages", bad_avg), ("timestamp", bad_ts), ("geometry", bad_geom),
                       ("header key", keys_reordered)):
        expect_fail(f"decoder A {label}", lambda raw=raw: dec_a(raw))
        expect_fail(f"decoder B {label}", lambda raw=raw: dec_b(raw))
    print("selftest ok (2 synthetic members, both readers/decoders agree, 24 rejections)")


if __name__ == "__main__":
    main()
