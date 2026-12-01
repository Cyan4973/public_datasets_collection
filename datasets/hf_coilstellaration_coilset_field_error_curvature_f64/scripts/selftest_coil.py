"""Synthetic self-test for the CoilStellaration-specific decoding (no network, no data).

Covers: RangeFile over sparse byte ranges (used to read the results id columns from a
file prefix + footer), .npy v1/v2 header parsing, dapper base64 blobs, JSON nested
decimal lists (shortest round-trip check), the row extraction gate and its rejection
cases, and parquet decoding through RangeFile.
"""

from __future__ import annotations

import base64
import io
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import coilstellaration as cs  # noqa: E402
import minipq  # noqa: E402
import selftest_minipq as stm  # noqa: E402


def npy(values, shape, descr="<f8", fortran=False, version=1):
    header = "{'descr': '%s', 'fortran_order': %s, 'shape': (%s), }" % (
        descr,
        "True" if fortran else "False",
        ", ".join(str(d) for d in shape) + ("," if len(shape) == 1 else ""),
    )
    fmt = {"<f8": "<%dd", "<f4": "<%df", ">f8": ">%dd"}[descr]
    body = struct.pack(fmt % len(values), *values)
    pre = 10 if version == 1 else 12
    pad = 64 - (pre + len(header) + 1) % 64
    h = (header + " " * pad + "\n").encode("latin1")
    lenfield = struct.pack("<H", len(h)) if version == 1 else struct.pack("<I", len(h))
    return b"\x93NUMPY" + bytes([version, 0]) + lenfield + h + body


def blob(raw, with_len=True):
    d = {"dapper_is_blob": True, "file_suffix": ".npy", "content": base64.b64encode(raw).decode()}
    if with_len:
        d["content_length"] = len(raw)
    return d


def grid_values(nfp):
    import math

    theta = [((i % 81) + 0.5) * math.pi / 81 for i in range(81 * 161)]
    zeta = [(i // 81) * 2 * math.pi / (161 * nfp) for i in range(81 * 161)]
    return theta + zeta


def make_doc(n_coils=5, fe_shape=(81, 161), version=1, fe_vals=None, curv_shape=None, nfp=3, **over):
    nfe = fe_shape[0] * fe_shape[1]
    fe = fe_vals if fe_vals is not None else [1e-7 * (1.0001 ** i) + i * 1e-9 for i in range(nfe)]
    cshape = curv_shape or (n_coils, 401)
    curv = [((i % 97) - 40) * 0.731 + i * 1e-6 for i in range(cshape[0] * cshape[1])]
    doc = {
        "n_coils_per_half_period": n_coils,
        "normalized_field_error": blob(npy(fe, fe_shape, version=version)),
        "coil_curvatures": blob(npy(curv, cshape, version=version), with_len=False),
        "quadratic_flux": blob(npy([-1.0, 2.0], (2,))),
        "surf_eval_coords": blob(npy(grid_values(nfp), (2, 81, 161))),
        "coil_eval_params": blob(npy([i * 0.0157 for i in range(401)], (401,))),
    }
    doc.update(over)
    return json.dumps(doc).encode(), fe, curv


def expect_reject(doc_bytes, label):
    try:
        cs.extract_row(doc_bytes)
    except cs.RowReject:
        return
    raise AssertionError(f"expected rejection: {label}")


def test_range_file():
    data = bytes(range(256)) * 40
    rf = cs.RangeFile([(0, data[:1000]), (9000, data[9000:])])
    rf.seek(10)
    assert rf.read(5) == data[10:15]
    rf.seek(995)
    assert rf.read(4096) == data[995:1000]  # truncated at segment end
    rf.seek(9100)
    assert rf.read() == data[9100:]
    try:
        rf.seek(5000)
        rf.read(1)
        raise AssertionError("read outside ranges should fail")
    except IOError:
        pass
    print("rangefile ok")


def test_npy_and_rows():
    for version in (1, 2):
        doc, fe, curv = make_doc(n_coils=6, version=version)
        row = cs.extract_row(doc)
        shape, pay, lo, hi, enc = row["normalized_field_error"]
        assert enc == "npy_blob"
        assert shape == (81, 161) and pay == struct.pack("<%dd" % len(fe), *fe)
        assert lo == min(fe) and hi == max(fe)
        assert "coil_curvatures" not in row  # not emitted
        assert row["n_coils"] == 6 and row["n_field_periods"] == 3
    for nfp in (2, 4, 5):
        assert cs.extract_row(make_doc(nfp=nfp)[0])["n_field_periods"] == nfp
    nfe = 81 * 161
    good_fe = [1e-6 + i * 1e-9 for i in range(nfe)]
    expect_reject(make_doc(fe_shape=(80, 161))[0], "field shape")
    # curvature is not emitted, so its shape does not gate the row
    assert cs.extract_row(make_doc(n_coils=5, curv_shape=(4, 401))[0])["n_coils"] == 5
    expect_reject(make_doc(n_coils=3)[0], "n_coils out of range")
    expect_reject(make_doc(fe_vals=[0.5] * nfe)[0], "constant field")
    expect_reject(make_doc(fe_vals=[float("nan")] + good_fe[1:])[0], "nan")
    expect_reject(make_doc(fe_vals=[float("inf")] + good_fe[1:])[0], "inf")
    expect_reject(make_doc(fe_vals=[-1e-9] + good_fe[1:])[0], "negative field error")
    bad = json.loads(make_doc()[0])
    bad["normalized_field_error"] = blob(npy(good_fe, (81, 161), descr="<f4"))
    expect_reject(json.dumps(bad).encode(), "float32 descr")
    bad["normalized_field_error"] = blob(npy(good_fe, (81, 161), fortran=True))
    expect_reject(json.dumps(bad).encode(), "fortran order")
    bad["normalized_field_error"] = blob(npy(good_fe, (81, 161), descr=">f8"))
    expect_reject(json.dumps(bad).encode(), "big-endian")
    raw = npy(good_fe, (81, 161))
    bad["normalized_field_error"] = {**blob(raw), "content_length": len(raw) + 1}
    expect_reject(json.dumps(bad).encode(), "content_length mismatch")
    bad["normalized_field_error"] = blob(raw[:-8])
    expect_reject(json.dumps(bad).encode(), "truncated payload")
    bad["normalized_field_error"] = {"dapper_is_blob": True, "file_suffix": ".npy", "content": "@@@"}
    expect_reject(json.dumps(bad).encode(), "bad base64")
    expect_reject(b"not json", "not json")
    bad = json.loads(make_doc()[0])
    bad["surf_eval_coords"] = blob(npy(grid_values(3)[:-81], (2, 80, 161)))
    expect_reject(json.dumps(bad).encode(), "surf_eval_coords shape")
    g = grid_values(3)
    g[5] += 1e-6
    bad2 = json.loads(make_doc()[0])
    bad2["surf_eval_coords"] = blob(npy(g, (2, 81, 161)))
    expect_reject(json.dumps(bad2).encode(), "poloidal grid off lattice")
    expect_reject(make_doc(nfp=7)[0], "nfp out of range")
    assert cs.extract_row(make_doc(n_coils=None, curv_shape=(5, 401))[0])["n_coils"] is None  # null kept as metadata
    expect_reject(make_doc(n_coils=5.0, curv_shape=(5, 401))[0], "n_coils float")
    del bad["surf_eval_coords"]
    expect_reject(json.dumps(bad).encode(), "missing surf_eval_coords")
    bad = json.loads(make_doc()[0])
    del bad["normalized_field_error"]
    expect_reject(json.dumps(bad).encode(), "missing normalized_field_error")
    print("npy/row gate ok")


def nested(vals, shape):
    if len(shape) == 1:
        return list(vals)
    step = len(vals) // shape[0]
    return [nested(vals[i * step : (i + 1) * step], shape[1:]) for i in range(shape[0])]


def json_style(text):
    """Re-render shortest decimals in the source's non-Python style: e-6 exponents, long positionals."""
    import re

    text = text.replace("5.5e-05", "0.000055")
    return re.sub(r"e-0(\d)", r"e-\1", text)


def test_json_list_rows():
    import math

    fe = [1e-7 * (1.0001 ** i) + i * 1e-9 for i in range(81 * 161)]
    fe[0] = 5.5e-05
    fe[1] = 7.175290419593477e-06
    fe[2] = 0.0
    curv = [math.sin(i * 0.01) * 37.1 + i * 1e-7 for i in range(4 * 401)]
    grid = grid_values(4)
    doc = {
        "n_coils_per_half_period": 4,
        "normalized_field_error": nested(fe, (81, 161)),
        "coil_curvatures": nested(curv, (4, 401)),
        "surf_eval_coords": nested(grid, (2, 81, 161)),
        "coil_eval_params": [i * 0.0157 for i in range(401)],
        "minor_radius": 0.1,
    }
    text = json_style(json.dumps(doc))
    assert "7.175290419593477e-6" in text and "0.000055" in text
    row = cs.extract_row(text.encode())
    shape, pay, lo, hi, enc = row["normalized_field_error"]
    assert enc == "json_decimal_list" and shape == (81, 161)
    assert pay == struct.pack("<%dd" % len(fe), *fe), "JSON list must pack to the exact doubles"
    assert row["n_field_periods"] == 4
    # same coilset as an .npy blob row gives identical bytes
    doc_b = dict(doc)
    doc_b["normalized_field_error"] = blob(npy(fe, (81, 161)))
    doc_b["coil_curvatures"] = blob(npy(curv, (4, 401)))
    rb = cs.extract_row(json.dumps(doc_b).encode())
    assert rb["normalized_field_error"][1] == row["normalized_field_error"][1]
    assert rb["normalized_field_error"][4] == "npy_blob"
    # rejections specific to the JSON-list encoding
    t = text.replace("7.175290419593477e-6", "7.1752904195934770001e-6", 1)
    expect_reject(t.encode(), "non-shortest decimal")
    t = text.replace("7.175290419593477e-6", "7.17529e-6", 1)  # shortest of a different double: accepted, value differs
    assert cs.extract_row(t.encode())["normalized_field_error"][1] != row["normalized_field_error"][1]
    for bad_val, label in (('NaN', "NaN token"), ('Infinity', "Infinity token"), ('1', "int element"), ('null', "null element"), ('true', "bool element")):
        expect_reject(text.replace("7.175290419593477e-6", bad_val, 1).encode(), label)
    d2 = json.loads(text)
    d2["normalized_field_error"][3] = d2["normalized_field_error"][3][:-1]
    expect_reject(json.dumps(d2).encode(), "ragged list")
    d2 = json.loads(text)
    d2["normalized_field_error"][0][5] = -1e-12
    expect_reject(json.dumps(d2).encode(), "negative field error (list)")
    d2 = json.loads(text)
    d2["normalized_field_error"] = []
    expect_reject(json.dumps(d2).encode(), "empty list")
    try:
        cs.extract_row(text.replace("7.175290419593477e-6", "NaN", 1).encode())
    except cs.RowReject as exc:
        assert exc.category == "json non-finite constant", exc.category
    print("json-list row gate ok")


def test_parquet_through_ranges():
    # fixture constraint: at most 4 distinct dictionary values among the first 5 rows
    rows = [b'{"a": 1}', None, b'{"b": 2.5}', b'{"a": 1}', b'{"c": [1,2]}'] + [
        (b'{"x": %d}' % i) * (i + 1) if i % 3 else None for i in range(11)
    ]
    ids = [b"D%05d" % i for i in range(len(rows))]
    pq = stm.build_parquet(rows, ids)
    meta, _ = minipq.read_footer(pq[-4096:], len(pq))
    info = minipq.describe(meta)
    cols = info["row_groups"][0]["columns"]
    j = cols[1]
    end_cols = max(min(c["data_page_offset"], c["dictionary_page_offset"] or c["data_page_offset"]) + c["compressed"] for c in cols)
    footer_len = struct.unpack_from("<I", pq, len(pq) - 8)[0] + 8
    rf = cs.RangeFile([(0, pq[:end_cols]), (len(pq) - footer_len, pq[-footer_len:])])
    assert list(minipq.iter_byte_array_column(rf, cols[0], 0)) == ids
    assert list(minipq.iter_byte_array_column(rf, j, 1)) == rows
    ref = list(minipq.iter_byte_array_column(io.BytesIO(pq), j, 1))
    assert ref == rows
    print("parquet via RangeFile ok")


if __name__ == "__main__":
    test_range_file()
    test_npy_and_rows()
    test_json_list_rows()
    test_parquet_through_ranges()
    print("selftest_coil ok")
