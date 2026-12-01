#!/usr/bin/env python3
"""Synthetic self-test for gsfc_h5.py and the mascon transpose/verify paths.

Writes a small HDF5 file in the same style as the GSFC mascon file (v0
superblock, v1 object headers with continuation blocks, compact link-message
groups next to a symbol-table group, contiguous and compact f64 datasets, a
dense-storage group and a filtered dataset) and checks that the reader and
both month-extraction paths (build: array slicing; verify: strided memoryview)
reproduce the expected columns exactly.
"""
from __future__ import annotations

import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import gsfc_h5  # noqa: E402
import mascons  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def msg(mtype: int, payload: bytes) -> bytes:
    padded = payload + b"\x00" * (-len(payload) % 8)
    return struct.pack("<HHB3x", mtype, len(padded), 0) + padded


def dataspace(dims) -> bytes:
    return struct.pack("<BBBB4x", 1, len(dims), 1, 0) + struct.pack(f"<{len(dims)}Q", *dims) * 2


F64 = bytes([0x11, 0x20, 0x3F, 0x00]) + struct.pack("<I", 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)


def link(name: str, address: int) -> bytes:
    raw = name.encode()
    return bytes([1, 0x10, 1, len(raw)]) + raw + struct.pack("<Q", address)


class Writer:
    def __init__(self):
        self.buf = bytearray(96)  # superblock placeholder

    def put(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf.append(0)
        address = len(self.buf)
        self.buf += data
        return address

    def header(self, messages: list[bytes], split: int | None = None) -> int:
        """v1 object header; messages[split:] go to a continuation block."""
        first, rest = (messages, []) if split is None else (messages[:split], messages[split:])
        count = len(messages)
        if rest:
            block = b"".join(rest)
            caddr = self.put(block)
            first = first + [msg(0x10, struct.pack("<QQ", caddr, len(block)))]
            count += 1
        body = b"".join(first)
        return self.put(struct.pack("<BBHII4x", 1, 0, count, 1, len(body)) + body)

    def dataset(self, dims, values, compact=False, filtered=False) -> int:
        data = struct.pack(f"<{len(values)}d", *values)
        if compact:
            layout = struct.pack("<BBH", 3, 0, len(data)) + data
        else:
            layout = struct.pack("<BBQQ", 3, 1, self.put(data), len(data))
        messages = [msg(0x01, dataspace(dims)), msg(0x03, F64)]
        if filtered:
            messages.append(msg(0x0B, struct.pack("<BBHHHI", 2, 1, 1, 0, 1, 6)))
        messages.append(msg(0x08, layout))
        return self.header(messages)

    def compact_group(self, links: dict[str, int], split: int | None = None) -> int:
        messages = [msg(0x02, struct.pack("<BBQQ", 0, 0, UNDEF, UNDEF)), msg(0x0A, b"\x00" * 8)]
        messages += [msg(0x06, link(name, addr)) for name, addr in links.items()]
        return self.header(messages, split)

    def symbol_group(self, links: dict[str, int]) -> int:
        heap_data = bytearray(8)  # offset 0 = empty name
        offsets = {}
        for name in links:
            offsets[name] = len(heap_data)
            heap_data += name.encode() + b"\x00"
            heap_data += b"\x00" * (-len(heap_data) % 8)
        data_addr = self.put(bytes(heap_data))
        heap = self.put(b"HEAP" + bytes([0, 0, 0, 0]) + struct.pack("<QQQ", len(heap_data), UNDEF, data_addr))
        entries = b"".join(struct.pack("<QQII16x", offsets[n], a, 0, 0) for n, a in sorted(links.items()))
        snod = self.put(b"SNOD" + bytes([1, 0]) + struct.pack("<H", len(links)) + entries)
        last_key = offsets[sorted(links)[-1]]
        tree = self.put(b"TREE" + bytes([0, 0]) + struct.pack("<HQQ", 1, UNDEF, UNDEF)
                        + struct.pack("<QQQ", 0, snod, last_key))
        return self.header([msg(0x11, struct.pack("<QQ", tree, heap))])

    def finish(self, root: int) -> bytes:
        sb = bytearray(b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]))
        sb += struct.pack("<HHI", 4, 16, 0)
        sb += struct.pack("<QQQQ", 0, UNDEF, len(self.buf), UNDEF)
        sb += struct.pack("<QQII16x", 0, root, 0, 0)
        assert len(sb) == 96
        self.buf[:96] = sb
        return bytes(self.buf)


def expect_error(fn, needle: str) -> None:
    try:
        fn()
    except (gsfc_h5.H5Error, SystemExit) as exc:
        if needle not in str(exc):
            raise AssertionError(f"wrong error {exc!r}, wanted {needle!r}")
        return
    raise AssertionError(f"no error raised (wanted {needle!r})")


def main() -> None:
    m, t = 7, 5
    cmwe = [round((i + 1) * 1.37 - j * 0.731 + (i * j) % 3 * 0.019, 6) for i in range(m) for j in range(t)]
    w = Writer()
    cmwe_h = w.dataset((m, t), cmwe)
    solution = w.compact_group({"cmwe": cmwe_h}, split=1)
    ydy = [2002.0, 2002.0, 2003.0, 2017.0, 2018.0,
           108.0, 130.5, 20.0, 161.0, 167.0,
           2002.29, 2002.36, 2003.05, 2017.44, 2018.46]
    t_ydy = w.dataset((3, t), ydy, compact=True)
    t_mid = w.dataset((1, t), [108.0, 131.0, 385.0, 5640.0, 6010.0])
    time_g = w.symbol_group({"yyyy_doy_yrplot_middle": t_ydy, "ref_days_middle": t_mid})
    size_g = w.compact_group({"N_mascons": w.dataset((1, 1), [float(m)]),
                              "N_mascon_times": w.dataset((1, 1), [float(t)])})
    dense = w.header([msg(0x0A, b"\x00" * 8), msg(0x02, struct.pack("<BBQQ", 0, 0, 12345, 678))])
    bad = w.dataset((m, t), cmwe, filtered=True)
    unc = w.compact_group({"bad": bad})
    root = w.compact_group({"solution": solution, "time": time_g, "size": size_g,
                            "mascon": dense, "uncertainty": unc}, split=2)
    raw = w.finish(root)

    h5 = gsfc_h5.H5File(gsfc_h5.BytesSource(raw))
    listing = {e["path"]: e for e in h5.walk()}
    assert listing["/solution/cmwe"]["shape"] == [m, t], listing["/solution/cmwe"]
    assert listing["/time/yyyy_doy_yrplot_middle"]["layout"] == "compact"
    assert "dense" in listing["/mascon"]["note"]
    assert listing["/uncertainty/bad"]["filters"] == [1]
    expect_error(lambda: h5.resolve("/mascon/lat_center"), "dense")
    expect_error(lambda: h5.read_raw(h5.dataset("/uncertainty/bad")), "filter")
    expect_error(lambda: mascons.cmwe_info(h5, m, t, "/uncertainty/bad"), "filter")
    expect_error(lambda: mascons.cmwe_info(h5, m + 1, t), "shape")
    expect_error(lambda: h5.resolve("/solution/missing"), "missing")

    mascons.check_sizes(h5, m, t)
    tags = mascons.read_time(h5, t)
    assert [x["year"] for x in tags] == [2002, 2002, 2003, 2017, 2018]
    assert tags[1]["doy_middle"] == 130.5
    assert mascons.sample_name(tags[1]) == "cmwe_s001_2002_doy130.bin"

    info = mascons.cmwe_info(h5, m, t)
    cols = mascons.month_columns_build(h5, info, m, t)
    view = memoryview(raw)
    for j in range(t):
        naive = [cmwe[i * t + j] for i in range(m)]
        built = mascons.column_bytes_le(cols[j])
        assert built == struct.pack(f"<{m}d", *naive), f"build column {j} mismatch"
        verified = mascons.month_column_verify(view, info["data_addr"], m, t, j)
        assert verified == built, f"verify column {j} mismatch"
        mascons.check_month(struct.unpack(f"<{m}d", built), f"month {j}")
    expect_error(lambda: mascons.check_month([1.0] * m, "c"), "constant")
    expect_error(lambda: mascons.check_month([1.0, float("nan")] + [2.0] * (m - 2), "n"), "non-finite")

    # header message-count corruption must be detected
    corrupt = bytearray(raw)
    struct.pack_into("<H", corrupt, root + 2, 99)
    expect_error(lambda: gsfc_h5.H5File(gsfc_h5.BytesSource(bytes(corrupt))).walk(), "message count")
    print(f"selftest ok: {len(raw)} byte synthetic HDF5, {len(listing)} objects, {t} months x {m} mascons")


if __name__ == "__main__":
    main()
