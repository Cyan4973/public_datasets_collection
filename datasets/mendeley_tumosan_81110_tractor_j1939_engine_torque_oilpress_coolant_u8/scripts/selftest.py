"""Self-test of both zip readers and both converters on synthetic inputs."""
import io
import os
import sys
import zipfile

os.environ.setdefault("DATA_ROOT", "/nonexistent")
for k in ("DOWNLOAD_DIR", "SAMPLES_DIR", "INDEX_DIR", "RECIPE_DIR"):
    os.environ.setdefault(k, "/nonexistent")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import tumosan_convert as C  # noqa: E402
import tumosan_pins as P  # noqa: E402
import tumosan_verify as V  # noqa: E402
import tumosan_zip as Z  # noqa: E402


def expect_fail(fn, arg, exc):
    try:
        fn(arg)
    except exc:
        return
    raise AssertionError("%s(%r) did not fail" % (fn.__name__, arg))


def row(t, torque, oil, keypad="1.00"):
    f = ["0.00"] * 18
    f[0] = str(t)
    f[1] = torque
    f[4] = oil
    f[14] = keypad
    return "\t".join(f)


def main():
    # Converter A and B agree on the full lattice.
    for v in range(-125, 126):
        s = "%d.00" % v
        assert C.torque_code(s) == V.torque_b(s) == v + 125
    for v in range(0, 1001, 4):
        s = "%d.00" % v
        assert C.oil_code(s) == V.oil_b(s) == v // 4
    assert C.torque_code("0") == V.torque_b("0") == 125
    for bad in ["75.50", "-126.00", "126.00", "", " 7.00", "nan", "inf", "1e1x", "abc"]:
        expect_fail(C.torque_code, bad, C.ConvertError)
        expect_fail(V.torque_b, bad, V.Bad)
    for bad in ["418.00", "1004.00", "-4.00", "360.10", "", "NaN"]:
        expect_fail(C.oil_code, bad, C.ConvertError)
        expect_fail(V.oil_b, bad, V.Bad)

    # Table parser A: grid, keypad, row count.
    torques = ["75.00", "74.00", "-3.00", "101.00"]
    oils = ["416.00", "412.00", "40.00", "360.00"]
    body = "\t".join(P.HEADER) + "\n" + "".join(
        row(100 * i, t, o) + "\n" for i, (t, o) in enumerate(zip(torques, oils)))
    cols = C.parse_table(body, P.HEADER, 4, "1.00")
    assert bytes(cols["ActualEngine_PercTorque"]) == bytes([200, 199, 122, 226])
    assert bytes(cols["EngOilPress"]) == bytes([104, 103, 10, 90])
    gap = body.replace("\n200\t", "\n300\t")
    for text, n, kp in [(gap, 4, "1.00"), (body, 5, "1.00"), (body, 4, "2.00"),
                        (body.rstrip("\n"), 4, "1.00")]:
        try:
            C.parse_table(text, P.HEADER, n, kp)
        except C.ConvertError:
            continue
        raise AssertionError("parse_table accepted a bad table")

    # Reader A and reader B on a synthetic zip laid out like the upstream one.
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(P.PREFIX + "FIELD_FILES.rar", b"Rar!\x1a\x07\x01\x00" * 100)
        zf.writestr(P.PREFIX + "FIELD_1_TUMOSAN_81110P_TILLAGE_OP_RAW.tab", body)
    buf = mem.getvalue()
    entries, _o, _s = Z.read_central_directory(buf)
    name = P.PREFIX + "FIELD_1_TUMOSAN_81110P_TILLAGE_OP_RAW.tab"
    assert Z.read_member(buf, entries[name], name) == body.encode()
    with zipfile.ZipFile(io.BytesIO(buf)) as zf:
        assert zf.read(name) == body.encode()
    corrupt = bytearray(buf)
    corrupt[entries[name]["offset"] + 30 + len(name.encode()) + 5] ^= 0xFF
    try:
        Z.read_member(bytes(corrupt), entries[name], name)
    except Exception:
        pass
    else:
        raise AssertionError("reader A accepted a corrupted member")
    print("selftest ok")


if __name__ == "__main__":
    main()
