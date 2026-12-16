#!/usr/bin/env python3
"""Synthetic self-test for h5lite.py and siconc.py (no network, no real data).

* lookup3 against Bob Jenkins' reference vectors;
* 4-byte HDF5 shuffle / unshuffle vectors, round trip, and agreement between
  h5lite.unshuffle and the independent per-element verify_unshuffle4;
* noleap calendar vectors (days since 1850-01-01, mid-day stamps) for both
  date implementations;
* the two statistics paths (build set-based, verify bit-pattern/sorted) agree
  on a field with fill cells, zeros, -0.0, 100.0 and fractional values;
* an end-to-end pair of synthetic NetCDF4-like files mirroring the real GFDL
  layout at a small size: checksummed superblock v2 pointing at a version-2
  object header, compact links and attributes, siconc (time, lat, lon) float32
  LE chunked one day per chunk with shuffle(4)+deflate, a version-3 fill value
  message holding float32 1e20, a fixed fill (no-ocean) mask, chunks stored out
  of order, time (mid-day stamps) and time_bnds chunked one step per chunk, and
  lat/lon cell-centre coordinates; build() must reproduce every field byte for
  byte, fill cells included, and verify() must pass;
* corruption cases must be rejected: big-endian datatype, a fletcher32
  filter, a nonzero chunk filter mask, a missing chunk, a NaN, a moved fill
  cell, a value above 100, a negative value, a non-fill 1e19 value, a
  degenerate field, a time gap, a gap between files, a wrong variant_label, a
  wrong fill value message, wrong units, a damaged superblock checksum, a
  damaged object header checksum, a tampered sample, an orphan sample file.
"""
from __future__ import annotations

import json
import random
import shutil
import struct
import sys
import tempfile
import zlib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import h5lite  # noqa: E402
import siconc as sc  # noqa: E402
from h5lite import UNDEF, H5Error, lookup3  # noqa: E402

Y, X = 4, 6
FILL_POS = (0, 5, 13, 23)
F32_BE = bytes.fromhex("11211f000400000000002000170800177f000000")
LICENSE = ("CMIP6 model data produced by NOAA-GFDL is licensed under a Creative Commons Attribution-ShareAlike 4.0 "
           "International License (https://creativecommons.org/licenses/).")
GRID = ("seaIce data regridded from tripolar - nominal 0.25 deg latitude/longitude to 90,144; "
        "interpolation method: conserve_order1")
FILES = [
    {"name": "a.nc", "size": None, "tracking_id": "hdl:21.14100/aaaa", "n_time": 4, "time_first": 51100.5,
     "date_first": "19900101", "date_last": "19900104"},
    {"name": "b.nc", "size": None, "tracking_id": "hdl:21.14100/bbbb", "n_time": 3, "time_first": 51104.5,
     "date_first": "19900105", "date_last": "19900107"},
]
SPEC = dict(sc.SPEC, n_lat=Y, n_lon=X, fill_cells=len(FILL_POS), min_distinct_values=5, min_ice_cells=5,
            files=FILES)


def check(condition: bool, what: str) -> None:
    if not condition:
        raise SystemExit(f"selftest FAILED: {what}")


def expect_error(fn, what: str) -> None:
    try:
        fn()
    except (sc.RecipeError, H5Error):
        return
    raise SystemExit(f"selftest FAILED: {what} was not rejected")


def test_units() -> None:
    check(lookup3(b"") == 0xDEADBEEF, "lookup3 empty")
    check(lookup3(b"Four score and seven years ago") == 0x17770551, "lookup3 vector 1")
    check(lookup3(b"Four score and seven years ago", 1) == 0xCD628161, "lookup3 vector 2")
    data = bytes(range(12))
    shuffled = bytes([0, 4, 8, 1, 5, 9, 2, 6, 10, 3, 7, 11])
    check(h5lite.shuffle(data, 4) == shuffled, "forward shuffle vector")
    check(h5lite.unshuffle(shuffled, 4) == data, "unshuffle vector")
    check(sc.verify_unshuffle4(shuffled) == data, "independent unshuffle vector")
    blob = bytes((i * 37 + 11) & 0xFF for i in range(4099))
    check(h5lite.unshuffle(h5lite.shuffle(blob, 4), 4) == blob, "shuffle round trip with tail")
    check(sc.verify_unshuffle4(h5lite.shuffle(blob, 4)) == blob, "independent unshuffle with tail")
    check(sc.FILL_BITS == 0x60AD78EC, f"fill bit pattern {sc.FILL_BITS:#x}")
    for days, want in ((0.5, "18500101"), (58.5, "18500228"), (59.5, "18500301"), (364.5, "18501231"),
                       (51100.5, "19900101"), (58399.5, "20091231"), (58400.5, "20100101"),
                       (60224.5, "20141231")):
        check(sc.noleap_date(days) == want, f"noleap_date({days})")
        check(sc.verify_date(days) == want, f"verify_date({days})")
    expect_error(lambda: sc.noleap_date(51100.0), "whole-day time stamp")
    expect_error(lambda: sc.verify_date(51100.25), "quarter-day time stamp (verify)")
    vals = [1e20, 0.0, -0.0, 100.0, 100.0, 0.001, 37.25, 99.5] + [0.5 * (i + 1) for i in range(12)]
    raw = struct.pack(f"<{len(vals)}f", *vals)
    spec = dict(SPEC, fill_cells=1)
    a, pa = sc.field_stats(raw, spec, None)
    b, pb = sc.verify_stats(raw, spec)
    check(a == b and pa == pb == (0,), f"stats paths disagree: {a} vs {b}")
    check(a["fill_values"] == 1 and a["zero_values"] == 2 and a["negative_zero_values"] == 1
          and a["hundred_values"] == 2 and a["ice_values"] == 17 and a["max"] == 100.0, f"stats {a}")


# --------------------------------------------------- synthetic HDF5 writer
def checksummed(body: bytes) -> bytes:
    return body + struct.pack("<I", lookup3(body))


def message(mtype: int, payload: bytes) -> bytes:
    return struct.pack("<BHB", mtype, len(payload), 0) + payload


def ohdr(messages: list[tuple[int, bytes]]) -> bytes:
    body = b"".join(message(t, p) for t, p in messages)
    return checksummed(b"OHDR" + bytes([2, 0x02]) + struct.pack("<I", len(body)) + body)


def dataspace(dims: tuple[int, ...]) -> bytes:
    return bytes([2, len(dims), 0, 1]) + struct.pack(f"<{len(dims)}Q", *dims)


def attr(name: str, datatype: bytes, space: bytes, data: bytes) -> bytes:
    raw_name = name.encode() + b"\x00"
    return (bytes([3, 0]) + struct.pack("<HHH", len(raw_name), len(datatype), len(space)) + b"\x00"
            + raw_name + datatype + space + data)


def str_attr(name: str, value: str) -> bytes:
    raw = value.encode()
    return attr(name, bytes([0x13, 0, 0, 0]) + struct.pack("<I", len(raw)), bytes([2, 0, 0, 0]), raw)


def f32_attr(name: str, value: float) -> bytes:
    return attr(name, sc.F32LE, dataspace((1,)), struct.pack("<f", value))


def link_payload(name: str, addr: int, order: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x04]) + struct.pack("<Q", order) + bytes([len(raw)]) + raw + struct.pack("<Q", addr)


def filters_v2(entries: list[tuple[int, list[int]]]) -> bytes:
    out = bytes([2, len(entries)])
    for fid, values in entries:
        out += struct.pack("<HHH", fid, 1, len(values)) + struct.pack(f"<{len(values)}I", *values)
    return out


SHUF_DEFL4 = filters_v2([(2, [4]), (1, [2])])
SHUF_DEFL8 = filters_v2([(2, [8]), (1, [2])])


def tree_leaf(entries: list[tuple[int, int, tuple[int, ...], int]], final: tuple[int, ...]) -> bytes:
    body = b"TREE" + bytes([1, 0]) + struct.pack("<H", len(entries)) + struct.pack("<QQ", UNDEF, UNDEF)
    for size, mask, offsets, addr in entries:
        body += struct.pack("<II", size, mask) + struct.pack(f"<{len(offsets)}Q", *offsets) + struct.pack("<Q", addr)
    body += struct.pack("<II", 0, 0) + struct.pack(f"<{len(final)}Q", *final)
    return body


def align(buf: bytearray) -> None:
    while len(buf) % 8:
        buf.append(0)


def make_fields(n: int, seed: int, opts: dict) -> list[list[float]]:
    rng = random.Random(seed)
    fields = []
    for _t in range(n):
        vals = []
        for i in range(Y * X):
            if i in FILL_POS:
                vals.append(1e20)
                continue
            r = rng.random()
            vals.append(0.0 if r < 0.3 else (100.0 if r < 0.35 else round(rng.uniform(0.001, 99.99), 3)))
        fields.append(vals)
    if opts.get("nan"):
        fields[1][3] = float("nan")
    if opts.get("move_fill"):
        fields[2][5], fields[2][6] = 12.5, 1e20
    if opts.get("over_100"):
        fields[1][4] = 100.5
    if opts.get("negative"):
        fields[1][4] = -0.25
    if opts.get("huge"):
        fields[1][4] = 1e19
    if opts.get("constant"):
        fields[1] = [1e20 if i in FILL_POS else 0.0 for i in range(Y * X)]
    return fields


def build_file(fspec: dict, seed: int, opts: dict | None = None) -> tuple[bytes, list[bytes]]:
    opts = opts or {}
    nt = fspec["n_time"]
    buf = bytearray(b"\x00" * 48)
    headers: dict[str, int] = {}

    def chunked_dataset(name, arrays, chunk_offsets, final, msgs, esize, order=None, masks=None, skip=None):
        entries = []
        order = order if order is not None else range(len(arrays))
        for k in order:
            if skip is not None and k == skip:
                continue
            stored = zlib.compress(h5lite.shuffle(arrays[k], esize), 2)
            entries.append((len(stored), (masks or {}).get(k, 0), chunk_offsets[k], len(buf)))
            buf.extend(stored)
        align(buf)
        btree = len(buf)
        buf.extend(tree_leaf(entries, final))
        align(buf)
        headers[name] = len(buf)
        out = []
        for mtype, payload in msgs:
            if mtype == 0x08:
                payload = payload[:3] + struct.pack("<Q", btree) + payload[11:]
            out.append((mtype, payload))
        buf.extend(ohdr(out))

    def layout(dims: tuple[int, ...]) -> bytes:
        return bytes([3, 2, len(dims)]) + struct.pack("<Q", 0) + struct.pack(f"<{len(dims)}I", *dims)

    fields = make_fields(nt, seed, opts)
    originals = [struct.pack(f"<{Y * X}f", *v) for v in fields]
    var_filters = SHUF_DEFL4
    if opts.get("fletcher"):
        var_filters = filters_v2([(2, [4]), (1, [2]), (3, [])])
    fill_msg = sc.FILL_MESSAGE_V3 if not opts.get("bad_fill_msg") else bytes([3, 0x2B]) + struct.pack("<If", 4, 0.0)
    var_msgs = [(0x01, dataspace((nt, Y, X))), (0x03, F32_BE if opts.get("big_endian") else sc.F32LE),
                (0x05, fill_msg), (0x0B, var_filters), (0x08, layout((1, Y, X, 4))),
                (0x0C, str_attr("units", "1" if opts.get("bad_units") else "%")),
                (0x0C, str_attr("standard_name", "sea_ice_area_fraction")),
                (0x0C, str_attr("long_name", "Sea Ice Area Fraction (Ocean Grid)")),
                (0x0C, str_attr("cell_methods", "area: mean where sea time: mean")),
                (0x0C, str_attr("interp_method", "conserve_order1")),
                (0x0C, f32_attr("_FillValue", 1e20)), (0x0C, f32_attr("missing_value", 1e20))]
    order = list(range(nt))[::-1]
    chunked_dataset("siconc", originals, [(t, 0, 0, 0) for t in range(nt)], (nt, Y, X, 4), var_msgs, 4,
                    order=order, masks={1: 1} if opts.get("mask") else None,
                    skip=1 if opts.get("drop_chunk") else None)
    times = [fspec["time_first"] + t for t in range(nt)]
    if opts.get("time_gap"):
        times[2] += 1.0
    t_arrays = [struct.pack("<d", t) for t in times]
    t_msgs = [(0x01, dataspace((nt,))), (0x03, sc.F64LE), (0x0B, SHUF_DEFL8), (0x08, layout((1, 8))),
              (0x0C, str_attr("units", "days since 1850-01-01 00:00:00")), (0x0C, str_attr("calendar", "noleap"))]
    chunked_dataset("time", t_arrays, [(t, 0) for t in range(nt)], (nt, 8), t_msgs, 8)
    b_arrays = [struct.pack("<2d", t - 0.5, t + 0.5) for t in times]
    b_msgs = [(0x01, dataspace((nt, 2))), (0x03, sc.F64LE), (0x0B, SHUF_DEFL8), (0x08, layout((1, 2, 8)))]
    chunked_dataset("time_bnds", b_arrays, [(t, 0, 0) for t in range(nt)], (nt, 2, 8), b_msgs, 8)
    lat = struct.pack(f"<{Y}d", *[-90.0 + 180.0 / (2 * Y) + 180.0 / Y * i for i in range(Y)])
    lon = struct.pack(f"<{X}d", *[360.0 / (2 * X) + 360.0 / X * i for i in range(X)])
    for name, arr, n in (("lat", lat, Y), ("lon", lon, X)):
        msgs = [(0x01, dataspace((n,))), (0x03, sc.F64LE), (0x0B, SHUF_DEFL8), (0x08, layout((n, 8)))]
        chunked_dataset(name, [arr], [(0, 0)], (n, 8), msgs, 8)
    gattrs = dict(sc.COMMON_ATTRS, tracking_id=fspec["tracking_id"])
    if opts.get("bad_variant"):
        gattrs["variant_label"] = "r2i1p1f1"
    names = ["lat", "lon", "siconc", "time", "time_bnds"]
    root_msgs = [(0x06, link_payload(n, headers[n], k)) for k, n in enumerate(names)]
    root_msgs += [(0x0C, str_attr(k, v)) for k, v in gattrs.items()]
    root_msgs += [(0x0C, str_attr("license", LICENSE)), (0x0C, str_attr("grid", GRID))]
    align(buf)
    root_addr = len(buf)
    buf.extend(ohdr(root_msgs))
    eof = len(buf)
    sb = b"\x89HDF\r\n\x1a\n" + bytes([2, 8, 8, 0]) + struct.pack("<4Q", 0, UNDEF, eof, root_addr)
    sb = checksummed(sb)
    check(len(sb) == 48, "superblock v2 length")
    buf[0:48] = sb
    return bytes(buf), originals


def write_pair(tmp: Path, label: str, opts_a: dict | None = None, opts_b: dict | None = None,
               spec_files: list | None = None) -> tuple[Path, list[Path], list[list[bytes]], dict]:
    root = tmp / label
    if root.exists():
        shutil.rmtree(root)
    root.mkdir(parents=True)
    files = [dict(f) for f in (spec_files or FILES)]
    paths, originals = [], []
    for k, (fspec, opts) in enumerate(zip(files, (opts_a, opts_b))):
        raw, orig = build_file(fspec, 11 + k, opts)
        path = root / fspec["name"]
        path.write_bytes(raw)
        fspec["size"] = len(raw)
        paths.append(path)
        originals.append(orig)
    return root, paths, originals, dict(SPEC, files=files)


def quiet(*_args) -> None:
    return None


def test_end_to_end(tmp: Path) -> None:
    root, paths, originals, spec = write_pair(tmp, "good")
    summary = sc.build(paths, root, spec, log=quiet)
    total = sum(f["n_time"] for f in FILES)
    check(summary["samples"] == total and summary["total_size_bytes"] == total * Y * X * 4, f"summary {summary}")
    check(summary["fill_cells_per_day"] == len(FILL_POS), "fill cells per day")
    rows = [json.loads(x) for x in (root / "index" / sc.DATASET_ID / "samples.jsonl").read_text().splitlines()]
    check([r["date_label"] for r in rows] == [f"199001{d:02d}" for d in range(1, total + 1)], "date labels")
    flat = [o for group in originals for o in group]
    for t, row in enumerate(rows):
        data = (root / row["sample_path"]).read_bytes()
        check(data == flat[t], f"field {t} bytes differ from the original")
        vals = [v for v in struct.unpack(f"<{Y * X}f", data) if v < 1e19]
        check(row["min"] == min(vals) and row["max"] == max(vals), "index min/max from stored f32, fill excluded")
        check(row["fill_values"] == len(FILL_POS), "fill count kept in place")
        t0 = 51100.5 + t
        check(row["time_bnds"] == [t0 - 0.5, t0 + 0.5], f"time_bnds row {t}")
    sc.verify(paths, root, None, spec, log=quiet)
    sample = root / rows[1]["sample_path"]
    good = sample.read_bytes()
    sample.write_bytes(good[:-4] + struct.pack("<f", 1e20 if good[-4:] != sc.FILL_F32_BYTES else 1.0))
    expect_error(lambda: sc.verify(paths, root, None, spec, log=quiet), "tampered sample")
    sample.write_bytes(good)
    orphan = sample.parent / "siconc_SIday_19891231.bin"
    orphan.write_bytes(good)
    expect_error(lambda: sc.verify(paths, root, None, spec, log=quiet), "orphan sample file")
    orphan.unlink()
    sc.verify(paths, root, None, spec, log=quiet)
    raw = paths[0].read_bytes()
    bad = bytearray(raw)
    bad[30] ^= 0x01  # superblock eof field -> checksum mismatch
    paths[0].write_bytes(bytes(bad))
    expect_error(lambda: sc.build(paths, root, dict(spec, files=[dict(spec["files"][0], size=None), spec["files"][1]]),
                                  log=quiet), "corrupted superblock")
    bad = bytearray(raw)
    root_addr = struct.unpack_from("<Q", bad, 36)[0]
    bad[root_addr + 20] ^= 0xFF
    paths[0].write_bytes(bytes(bad))
    expect_error(lambda: sc.build(paths, root, spec, log=quiet), "corrupted root object header")


def test_rejections(tmp: Path) -> None:
    cases = {
        "big_endian": "big-endian datatype",
        "fletcher": "fletcher32 filter in pipeline",
        "mask": "nonzero chunk filter mask",
        "drop_chunk": "missing chunk",
        "nan": "NaN value",
        "move_fill": "moved fill cell",
        "over_100": "value above 100",
        "negative": "negative value",
        "huge": "non-fill 1e19 value",
        "constant": "degenerate field",
        "time_gap": "time gap",
        "bad_variant": "wrong variant_label",
        "bad_fill_msg": "wrong fill value message",
        "bad_units": "wrong units",
    }
    for key, what in cases.items():
        for which in (0, 1):
            opts = ({key: True}, None) if which == 0 else (None, {key: True})
            root, paths, _orig, spec = write_pair(tmp, f"{key}_{which}", *opts)
            expect_error(lambda paths=paths, root=root, spec=spec: sc.build(paths, root, spec, log=quiet),
                         f"{what} (file {which})")
    gap_files = [FILES[0], dict(FILES[1], time_first=51105.5, date_first="19900106", date_last="19900108")]
    root, paths, _orig, spec = write_pair(tmp, "file_gap", spec_files=gap_files)
    expect_error(lambda: sc.build(paths, root, spec, log=quiet), "gap between files")
    # the verify path derives the fill mask independently: a moved fill cell must change it
    moved = make_fields(3, 5, {"move_fill": True})[2]
    _st, moved_pos = sc.verify_stats(struct.pack(f"<{Y * X}f", *moved), SPEC)
    check(moved_pos != FILL_POS and len(moved_pos) == len(FILL_POS), "verify_stats fill positions follow the data")
    stats_bad = struct.pack("<3f", 1e20, -1.0, 5.0)
    expect_error(lambda: sc.verify_stats(stats_bad, dict(SPEC, min_distinct_values=1, min_ice_cells=1)),
                 "verify_stats negative value")


def main() -> int:
    test_units()
    tmp = Path(tempfile.mkdtemp(prefix="gfdl_siconc_selftest_"))
    try:
        test_end_to_end(tmp)
        test_rejections(tmp)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("selftest ok: lookup3, 4-byte shuffle (two implementations), noleap mid-day calendar, stats paths, "
          "synthetic superblock-v2 two-file NetCDF4 build/verify, 33 rejection cases")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
