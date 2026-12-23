#!/usr/bin/env python3
"""Self-test on synthetic inputs (no network, no downloads).

1. Zip members: a stdlib-zipfile archive with deflated members, extra
   fields and an archive comment is parsed from its tail only (the data
   offset is taken from the local header, as discover.sh pins it); the member range is inflated and CRC-checked byte-exactly;
   corruption, a wrong pinned data offset and a truncated range are rejected.
2. ODIM VRADDH: synthetic AU63-like PVOLs (odd dims, cropped edge chunks,
   two-level out-of-order chunk B-trees, split object headers, VRADDH under
   different data<k> per sweep, an array attribute) decode byte-exactly with
   vraddh.extract_volume AND with verify_vraddh.rederive (independent path);
   regime mismatches (gate count, offset -1000) raise RegimeMismatch / return
   'regime'; structural defects (missing VRADDH, wrong radar, shuffle filter,
   big-endian, truncation) raise errors.
"""
from __future__ import annotations

import io
import random
import struct
import sys
import zipfile
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import verify_vraddh  # noqa: E402
import vraddh  # noqa: E402
from odim_h5 import H5Error  # noqa: E402
from synth_odim import SCALAR_DS, Writer, _dt_fixed, _pad8  # noqa: E402
from zipentry import ZipEntryError, inflate_entry, parse_central_directory  # noqa: E402

SIG = ((32.0, 9, 23, 250.0), (6.000000000000001, 7, 13, 250.0), (0.5, 5, 26, 250.0))
GAIN32 = struct.unpack("<f", struct.pack("<f", 0.1))[0]


def array_attr(name: str, n: int) -> bytes:
    dt = _dt_fixed(8, True)
    ds = struct.pack("<BBBx4xQ", 1, 1, 0, n)
    nb = name.encode() + b"\0"
    return (struct.pack("<BBHHH", 1, 0, len(nb), len(dt), len(ds)) + _pad8(nb) + _pad8(dt) + _pad8(ds)
            + struct.pack(f"<{n}q", *range(n)))


def make_volume(sig, values, *, vidx=None, offset=-300.0, gain=GAIN32, source="RAD:AU63,PLC:Berrima",
                cshape=(4, 6), shuffle=False, big=False, drop_vraddh_in=None, nbins_override=None,
                monitoring=True) -> bytes:
    w = Writer()
    how = {"sw_version": "20.31", "system": "DWSR2502C-14"}
    if monitoring:
        how["monitoring_calibration"] = 2.0
    root = {
        "what": w._empty_group({"object": "PVOL", "source": source, "version": "H5rad 2.4",
                                "date": "20230120", "time": "040000"}),
        "where": w._empty_group({"lat": -12.457, "lon": 130.925, "height": 51.0}),
        "how": w._empty_group(how),
    }
    for i, (el, nrays, nbins, rscale) in enumerate(sig, start=1):
        vi = (vidx or {}).get(i, 3)
        where_nbins = (nbins_override or {}).get(i, nbins)
        members = {
            "where": w._empty_group({"elangle": el, "nrays": nrays, "nbins": where_nbins, "rscale": rscale},
                                    split=True),
            "what": w._empty_group({"product": "SCAN"}),
        }
        for k in range(1, 5):
            if k == vi and i != drop_vraddh_in:
                q, g, o, nd, ud, vals = "VRADDH", gain, offset, 0.0, 1.0, values[i - 1]
            else:
                q, g, o, nd, ud = ("DBZH" if k == 1 else f"Q{k}"), 0.5, -32.0, 0.0, 0.0
                vals = [(r * 7 + k) % 256 for r in range(nrays * nbins)]
            mw = w._empty_group({"gain": g, "nodata": nd, "offset": o, "quantity": q, "undetect": ud})
            data = w.chunked_u16((nrays, nbins), vals, cshape, shuffle=shuffle and k == vi,
                                 big=big and k == vi)
            grp = {"data": data, "what": mw}
            if k == 1:
                heap_data = w.alloc(b"\0" * 8)
                heap = w.alloc(b"HEAP" + struct.pack("<B3xQQQ", 0, 8, 0xFFFFFFFFFFFFFFFF, heap_data))
                tree = w.alloc(b"TREE" + struct.pack("<BBHQQ", 0, 0, 0, 0xFFFFFFFFFFFFFFFF,
                                                     0xFFFFFFFFFFFFFFFF) + struct.pack("<Q", 0))
                grp["how"] = w.ohdr([(0x11, struct.pack("<QQ", tree, heap)),
                                     (0x0C, array_attr("rapic_DBZLVL", 15))])
            members[f"data{k}"] = w.group(grp)
        root[f"dataset{i}"] = w.group(members)
    return w.finish(w.group(root))


IN_RANGE_ROUND = sorted(x for x in vraddh.ROUND_LATTICE if 2734 <= x <= 3266)
FLOOR_LATTICE = {int(10 * (vraddh.VRADH_GAIN * c + vraddh.VRADH_OFFSET) // 1) + 3000 for c in range(1, 256)}


def _valid_code(rng) -> int:
    if rng.random() < 0.8:
        return rng.choice(IN_RANGE_ROUND)
    return rng.choice((rng.randrange(2500, 2734), rng.randrange(3267, 3500)))


def values_for(seed: int, sig, floor_in=()):
    """Round-era codes; sweeps listed in floor_in get one floor-era-only code."""
    rng = random.Random(seed)
    out = [[1 if rng.random() < 0.55 else (0 if rng.random() < 0.05 else _valid_code(rng))
            for _ in range(nr * nb)] for _e, nr, nb, _r in sig]
    floor_only = sorted(x for x in FLOOR_LATTICE - vraddh.ROUND_LATTICE if 2734 <= x <= 3266)
    for i in floor_in:
        out[i - 1][len(out[i - 1]) // 2] = floor_only[len(floor_only) // 2]
    return out


def must_raise(label, exc_types, fn, *a, **kw):
    try:
        fn(*a, **kw)
    except exc_types as exc:
        print(f"ok reject {label}: {str(exc)[:90]}")
        return
    raise SystemExit(f"FAIL: {label} was not rejected")


def zip_tests() -> None:
    rng = random.Random(7)
    payloads = {f"63_20230120_0{h}0000.pvol.h5": bytes(rng.randrange(256) for _ in range(5000 + 977 * h))
                for h in range(3)}
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("_file_list", b"list\n")
        for name, data in payloads.items():
            zi = zipfile.ZipInfo(name, (2023, 1, 20, 4, 0, 0))
            zi.compress_type = zipfile.ZIP_DEFLATED
            zi.extra = struct.pack("<HH", 0x5455, 5) + b"\x01abcd"  # local+central extra
            zf.writestr(zi, data)
        zf.comment = b"synthetic"
    archive = buf.getvalue()
    tail = archive[-4096:] if len(archive) > 4096 else archive
    entries = parse_central_directory(tail, len(archive))
    if [e["name"] for e in entries] != ["_file_list"] + list(payloads):
        raise SystemExit("FAIL: central directory names")
    for e in entries[1:]:
        lho = e["header_offset"]
        nlen, elen = struct.unpack_from("<HH", archive, lho + 26)
        data_rel = 30 + nlen + elen
        blob = archive[lho:lho + data_rel + e["compressed_size"]]
        raw = inflate_entry(blob, e["name"], data_rel, e["compressed_size"], e["uncompressed_size"], e["crc32"])
        if raw != payloads[e["name"]]:
            raise SystemExit(f"FAIL: member {e['name']} differs")
        if verify_vraddh.zlib.decompress(blob[data_rel:], -15) != raw:
            raise SystemExit("FAIL: raw inflate path differs")
    print(f"ok zip: {len(entries)} central entries parsed from tail, members inflate byte-exactly")
    e = entries[2]
    lho = e["header_offset"]
    nlen, elen = struct.unpack_from("<HH", archive, lho + 26)
    data_rel = 30 + nlen + elen
    blob = bytearray(archive[lho:lho + data_rel + e["compressed_size"]])
    args = (e["name"], data_rel, e["compressed_size"], e["uncompressed_size"], e["crc32"])
    bad = bytearray(blob)
    bad[data_rel + 40] ^= 0x55
    must_raise("corrupt deflate", (ZipEntryError, zlib.error), inflate_entry, bytes(bad), *args)
    must_raise("wrong data offset", ZipEntryError, inflate_entry, bytes(blob), e["name"], data_rel - 4,
               *args[2:])
    must_raise("truncated range", ZipEntryError, inflate_entry, bytes(blob[:-10]), *args)
    must_raise("wrong member", ZipEntryError, inflate_entry, bytes(blob), "other.h5", *args[1:])
    must_raise("tail without EOCD", ZipEntryError, parse_central_directory, archive[:-30], len(archive) - 30)
    short_tail = archive[-60:]
    must_raise("tail too short for the CD", ZipEntryError, parse_central_directory, short_tail, len(archive))


def lattice_tests() -> None:
    a = {x for x in vraddh.ROUND_LATTICE if 2734 <= x <= 3266}
    b = {x for x in verify_vraddh.LATTICE if 2734 <= x <= 3266}
    f = {x for x in FLOOR_LATTICE if 2734 <= x <= 3266}
    if a != b or len(a) != 159 or len(f) != 159 or len(a & f) > 100:
        raise SystemExit(f"FAIL: lattices round={len(a)} verify={len(b)} floor={len(f)} common={len(a & f)}")
    if not ({2997, 3000} <= a and {2996, 2999} <= f and not {2996, 2999} & a):
        raise SystemExit("FAIL: lattice spot values (judge example 2996/2999 floor vs 2997/3000 round)")
    print(f"ok lattices: round={len(a)} (verify formulation identical), floor={len(f)}, common={len(a & f)}")


def odim_tests() -> None:
    vals = values_for(1, SIG)
    flat = [v for s in vals for v in s]
    expect = struct.pack(f"<{len(flat)}H", *flat)
    verify_vraddh.SIG = tuple((round(e, 2), nb) for e, _nr, nb, _r in SIG)
    for cs in ((4, 6), (2, 5), (20, 30)):
        raw = make_volume(SIG, vals, vidx={1: 3, 2: 1, 3: 4}, cshape=cs)
        payload, meta = vraddh.extract_volume(raw, expected_sig=tuple((round(e, 2), nr, nb, r) for e, nr, nb, r in SIG))
        if payload != expect:
            raise SystemExit(f"FAIL: decoded VRADDH payload differs (chunks {cs})")
        if meta["moments"] != ["data3", "data1", "data4"]:
            raise SystemExit(f"FAIL: VRADDH moment selection {meta['moments']}")
        print(f"ok decode chunks {cs}: {len(flat)} codes, moments {meta['moments']}")
    st = vraddh.code_stats(expect)
    if (st["undetect_count"], st["nodata_count"]) != (flat.count(1), flat.count(0)):
        raise SystemExit(f"FAIL: stats {st}")
    print(f"ok stats undetect={st['undetect_share']:.3f} distinct={st['distinct_codes']}")

    # Independent verify path (its SIG patched to the synthetic signature;
    # it hardcodes nrays 360, so test with a 360-ray single-sweep volume).
    sig360 = ((0.5, 360, 21, 250.0),)
    vals360 = values_for(3, sig360)
    raw360 = make_volume(sig360, vals360, cshape=(40, 8))
    verify_vraddh.SIG = ((0.5, 21),)
    p_ind, reason = verify_vraddh.rederive(raw360)
    p_main, _ = vraddh.extract_volume(raw360, expected_sig=sig360)
    if reason or p_ind != p_main or p_main != struct.pack(f"<{360 * 21}H", *vals360[0]):
        raise SystemExit("FAIL: independent re-derivation differs")
    print("ok independent verify path matches (360 rays, cropped edge chunks)")
    if verify_vraddh.rederive(make_volume(sig360, vals360, offset=-1000.0))[1] != "regime":
        raise SystemExit("FAIL: verify path accepted offset -1000")
    if verify_vraddh.rederive(make_volume(sig360, vals360, monitoring=False))[1] != "regime":
        raise SystemExit("FAIL: verify path accepted a volume without how/monitoring_calibration")
    if verify_vraddh.rederive(make_volume(sig360, values_for(3, sig360, floor_in=(1,))))[1] != "regime":
        raise SystemExit("FAIL: verify path accepted a floor-era code")
    verify_vraddh.SIG = ((0.5, 22),)
    if verify_vraddh.rederive(raw360)[1] != "regime":
        raise SystemExit("FAIL: verify path accepted a different gate count")
    print("ok independent verify path flags regime mismatches")

    pinned = tuple((round(e, 2), nr, nb, r) for e, nr, nb, r in SIG)
    raw = make_volume(SIG, vals)
    other = ((32.0, 9, 23, 250.0), (6.0, 7, 14, 250.0), (0.5, 5, 26, 250.0))
    must_raise("gate-count regime", vraddh.RegimeMismatch, vraddh.extract_volume, raw, expected_sig=other)
    must_raise("offset -1000 regime", vraddh.RegimeMismatch, vraddh.extract_volume,
               make_volume(SIG, vals, offset=-1000.0), expected_sig=pinned)
    must_raise("gain regime", vraddh.RegimeMismatch, vraddh.extract_volume,
               make_volume(SIG, vals, gain=0.2), expected_sig=pinned)
    must_raise("no monitoring attrs (pre-2023-12 writer)", vraddh.RegimeMismatch, vraddh.extract_volume,
               make_volume(SIG, vals, monitoring=False), expected_sig=pinned)
    must_raise("floor-era code in sweep 3", vraddh.RegimeMismatch, vraddh.extract_volume,
               make_volume(SIG, values_for(1, SIG, floor_in=(3,))), expected_sig=pinned)
    payload, meta = vraddh.extract_volume(make_volume(SIG, vals, offset=-1000.0), expected_sig=pinned,
                                          check_regime=False)
    if payload != expect or meta["coding"][1] != -1000.0:
        raise SystemExit("FAIL: structural decode with check_regime=False")
    print("ok check_regime=False decodes the off-regime volume structurally")
    must_raise("missing VRADDH", H5Error, vraddh.extract_volume, make_volume(SIG, vals, drop_vraddh_in=2),
               expected_sig=pinned)
    must_raise("wrong radar", H5Error, vraddh.extract_volume, make_volume(SIG, vals, source="RAD:AU02"),
               expected_sig=pinned)
    must_raise("shuffle filter", H5Error, vraddh.extract_volume, make_volume(SIG, vals, shuffle=True),
               expected_sig=pinned)
    must_raise("big-endian", H5Error, vraddh.extract_volume, make_volume(SIG, vals, big=True),
               expected_sig=pinned)
    must_raise("where/nbins vs shape", (H5Error, vraddh.RegimeMismatch), vraddh.extract_volume,
               make_volume(SIG, vals, nbins_override={3: 27}), expected_sig=tuple(
                   (e, nr, 27 if i == 2 else nb, r) for i, (e, nr, nb, r) in enumerate(pinned)))
    must_raise("truncated", (H5Error, ValueError, IndexError, struct.error), vraddh.extract_volume,
               raw[:-100], expected_sig=pinned)


def main() -> None:
    zip_tests()
    lattice_tests()
    odim_tests()
    print("selftest passed")


if __name__ == "__main__":
    main()
