#!/usr/bin/env python3
"""Self-test for robomimic_h5 / robomimic_states on synthetic HDF5 files.

A tiny writer produces files in the same "earliest" layout as the upstream
demo_v15.hdf5 (superblock v0, v1 object headers, symbol-table groups split
over several SNODs, v1 attributes incl. variable-length strings in a global
heap, contiguous f64 datasets).  The good file must round-trip byte-exactly
through build and verify; each mutation must be rejected.
"""
from __future__ import annotations

import json
import struct
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import robomimic_h5 as rh  # noqa: E402
import robomimic_states as rs  # noqa: E402

UNDEF = 0xFFFFFFFFFFFFFFFF


def pad8(b: bytes) -> bytes:
    return b + b"\x00" * ((-len(b)) % 8)


DT_F8 = struct.pack("<BBBBI", 0x11, 0x20, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
DT_F8_BE = struct.pack("<BBBBI", 0x11, 0x21, 63, 0, 8) + struct.pack("<HHBBBBI", 0, 64, 52, 11, 0, 52, 1023)
DT_F4 = struct.pack("<BBBBI", 0x11, 0x20, 31, 0, 4) + struct.pack("<HHBBBBI", 0, 32, 23, 8, 0, 23, 127)
DT_I8 = struct.pack("<BBBBI", 0x10, 0x08, 0, 0, 8) + struct.pack("<HH", 0, 64)
DT_VSTR = struct.pack("<BBBBI", 0x19, 0x01, 0x01, 0, 16) + struct.pack("<BBBBI", 0x13, 0, 0, 0, 1)


def ds_simple(dims) -> bytes:
    return struct.pack("<BBB5x", 1, len(dims), 0) + b"".join(struct.pack("<Q", d) for d in dims)


DS_SCALAR = struct.pack("<BBB5x", 1, 0, 0)


class Writer:
    def __init__(self):
        self.buf = bytearray(96)  # superblock placeholder
        self.gheap: list[bytes] = []
        self.gcol_addr = None

    def alloc(self, data: bytes) -> int:
        while len(self.buf) % 8:
            self.buf += b"\x00"
        addr = len(self.buf)
        self.buf += data
        return addr

    def reserve(self, size: int) -> int:
        return self.alloc(b"\x00" * size)

    def patch(self, addr: int, data: bytes) -> None:
        self.buf[addr:addr + len(data)] = data

    @staticmethod
    def message(mtype: int, body: bytes, flags: int = 0) -> bytes:
        body = pad8(body)
        return struct.pack("<HHB3x", mtype, len(body), flags) + body

    def object_header(self, messages: list[bytes], split: bool = False) -> int:
        n = len(messages)
        if split and len(messages) > 2:
            # put the tail in a continuation block to exercise 0x0010
            tail = b"".join(messages[2:])
            cont_addr = self.alloc(tail)
            messages = messages[:2] + [self.message(0x0010, struct.pack("<QQ", cont_addr, len(tail)))]
            n += 1  # the count includes the continuation message itself
        body = b"".join(messages)
        return self.alloc(struct.pack("<BBHII4x", 1, 0, n, 1, len(body)) + body)

    def vstr(self, s: str) -> bytes:
        self.gheap.append(s.encode())
        return struct.pack("<I", len(s.encode())) + b"GCOLADDR" + struct.pack("<I", len(self.gheap))

    def attribute(self, name: str, dtype: bytes, space: bytes, data: bytes) -> bytes:
        nb = name.encode() + b"\x00"
        body = struct.pack("<BBHHH", 1, 0, len(nb), len(dtype), len(space)) + pad8(nb) + pad8(dtype) + pad8(space) + data
        return self.message(0x000C, body)

    def group(self, members: list[tuple[str, int]], attrs: list[bytes] = (), per_snod: int = 2) -> int:
        names = sorted(members)
        heap_data = bytearray(8)
        offsets = {}
        for name, _ in names:
            offsets[name] = len(heap_data)
            heap_data += pad8(name.encode() + b"\x00")
        heap_data_addr = self.alloc(bytes(heap_data))
        heap = self.alloc(b"HEAP" + b"\x00" * 4 + struct.pack("<QQQ", len(heap_data), UNDEF, heap_data_addr))
        snods = []
        for i in range(0, max(len(names), 1), per_snod):
            chunk = names[i:i + per_snod]
            ent = b"".join(struct.pack("<QQII16x", offsets[n], a, 0, 0) for n, a in chunk)
            snods.append((self.alloc(b"SNOD" + struct.pack("<BBH", 1, 0, len(chunk)) + ent), offsets[chunk[-1][0]] if chunk else 0))
        body = struct.pack("<Q", 0)
        for addr, key in snods:
            body += struct.pack("<QQ", addr, key)
        btree = self.alloc(b"TREE" + struct.pack("<BBHQQ", 0, 0, len(snods), UNDEF, UNDEF) + body)
        msgs = [self.message(0x0011, struct.pack("<QQ", btree, heap))] + list(attrs)
        return self.object_header(msgs)

    def dataset(self, dtype: bytes, dims, data: bytes, layout: str = "contiguous", filters: bool = False) -> int:
        addr = self.alloc(data)
        if layout == "contiguous":
            lay = struct.pack("<BBQQ", 3, 1, addr, len(data))
        else:
            lay = struct.pack("<BBBQ", 3, 2, len(dims) + 1, UNDEF) + b"".join(struct.pack("<I", d) for d in dims) + struct.pack("<I", 8)
        msgs = [self.message(0x0001, ds_simple(dims)), self.message(0x0003, dtype),
                self.message(0x0005, bytes([2, 2, 2, 0])), self.message(0x0008, lay)]
        if filters:
            msgs.append(self.message(0x000B, struct.pack("<BB6x", 1, 1) + struct.pack("<HHHH", 1, 0, 0, 1) + struct.pack("<I4x", 4)))
        msgs.append(self.message(0x0012, struct.pack("<BBxxI", 1, 0, 0)))
        return self.object_header(msgs, split=True)

    def finish(self, root: int) -> bytes:
        # global heap collection, then fix vlen string references
        objs = b""
        for i, s in enumerate(self.gheap, 1):
            objs += struct.pack("<HHIQ", i, 1, 0, len(s)) + pad8(s)
        objs += struct.pack("<HHIQ", 0, 0, 0, 0)
        size = 16 + len(objs)
        gcol = self.alloc(b"GCOL" + struct.pack("<B3xQ", 1, size) + objs)
        out = bytes(self.buf).replace(b"GCOLADDR", struct.pack("<Q", gcol))
        out = bytearray(out)
        sb = (b"\x89HDF\r\n\x1a\n" + bytes([0, 0, 0, 0, 0, 8, 8, 0]) + struct.pack("<HHI", 4, 16, 0)
              + struct.pack("<QQQQ", 0, UNDEF, len(out), UNDEF) + struct.pack("<QQII", 0, root, 1, 0)
              + struct.pack("<QQ", 0, 0))
        out[0:96] = sb
        return bytes(out)


def make_states(seed: int, T: int, D: int) -> list[float]:
    vals = []
    for t in range(T):
        vals.append(0.05 * t if t else 0.0)
        for c in range(1, D):
            if c == D - 1:
                vals.append(0.0)  # a static column (always zero), as in real files
            else:
                vals.append(((seed * 131 + c * 17 + t * 7) % 1000) / 997.0 - 0.5 + 1e-9 * seed)
    return vals


def make_file(env_name: str, D: int, n_demos: int, mutate: str = "", seed0: int = 0,
              copy_from: list[list[float]] | None = None) -> tuple[bytes, list[list[float]]]:
    w = Writer()
    demos = []
    states_list = []
    total = 0
    for i in range(n_demos):
        T = 5 + i
        st = copy_from[i] if (copy_from and i < len(copy_from)) else make_states(seed0 + i, T, D)
        T = len(st) // D
        if mutate == "nan" and i == 1:
            st = list(st)
            st[D + 2] = float("nan")
        if mutate == "time" and i == 0:
            st = list(st)
            st[D] = 0.0
        states_list.append(st)
        dtype, data = DT_F8, struct.pack(f"<{len(st)}d", *st)
        dims = (T, D)
        if mutate == "f4" and i == 0:
            dtype, data = DT_F4, struct.pack(f"<{len(st)}f", *st)
        if mutate == "be" and i == 0:
            dtype, data = DT_F8_BE, struct.pack(f">{len(st)}d", *st)
        if mutate == "dim" and i == 0:
            dims = (T * D // 1, 1)
        s_addr = w.dataset(dtype, dims, data, layout="chunked" if (mutate == "chunked" and i == 0) else "contiguous",
                           filters=(mutate == "filter" and i == 0))
        a_rows = T + (1 if mutate == "actions" and i == 0 else 0)
        acts = [0.1 * ((k % 7) - 3) for k in range(a_rows * 7)]
        a_addr = w.dataset(DT_F8, (a_rows, 7), struct.pack(f"<{len(acts)}d", *acts))
        ns = T + (1 if mutate == "num_samples" and i == 0 else 0)
        attrs = [w.attribute("num_samples", DT_I8, DS_SCALAR, struct.pack("<q", ns)),
                 w.attribute("model_file", DT_VSTR, DS_SCALAR, w.vstr("<mujoco model='base'/>"))]
        g = w.group([("states", s_addr), ("actions", a_addr)], attrs)
        demos.append((f"demo_{i}", g))
        total += T
    env = {"type": 1, "env_name": "WrongEnv" if mutate == "env" else env_name,
           "env_kwargs": {"robots": ["Panda"], "control_freq": 20}, "env_version": "1.5.0"}
    data_attrs = [w.attribute("total", DT_I8, DS_SCALAR, struct.pack("<q", total + (1 if mutate == "total" else 0))),
                  w.attribute("env_args", DT_VSTR, DS_SCALAR, w.vstr(json.dumps(env, indent=4)))]
    data_g = w.group(demos, data_attrs, per_snod=2)
    mask_g = w.group([])
    root = w.group([("data", data_g), ("mask", mask_g)])
    return w.finish(root), states_list


def write_tsv(path: Path, rows: list[dict]) -> None:
    cols = ["key", "relpath", "size", "sha256", "series", "split", "env_name", "state_dim", "n_demos"]
    lines = ["\t".join(cols)] + ["\t".join(str(r[c]) for c in cols) for r in rows]
    path.write_text("\n".join(lines) + "\n")


def setup(tmp: Path, mutate_ph: str = "", mutate_mh: str = ""):
    dl = tmp / "downloads" / rs.DATASET_ID
    dl.mkdir(parents=True)
    ph, ph_states = make_file("Lift", 6, 4, mutate_ph, seed0=0)
    # MH file: two copies of PH demos (must be dropped) + two new demos
    mh, _ = make_file("Lift", 6, 4, mutate_mh, seed0=100, copy_from=[ph_states[2], ph_states[0]])
    rows = []
    for key, split, blob, n in (("t_ph", "ph", ph, 4), ("t_mh", "mh", mh, 4)):
        (dl / f"{key}_demo_v15.hdf5").write_bytes(blob)
        rows.append({"key": key, "relpath": f"v1.5/t/{split}/demo_v15.hdf5", "size": len(blob), "sha256": "-",
                     "series": "lift_states_f64", "split": split, "env_name": "Lift", "state_dim": 6, "n_demos": n})
    write_tsv(tmp / "files.tsv", rows)
    return dl, rows


def run_build(tmp: Path, dl: Path) -> int:
    return rs.main(["build", "--downloads", str(dl), "--files-tsv", str(tmp / "files.tsv"), "--data-root", str(tmp)])


def main() -> int:
    import contextlib
    import io
    failures = 0
    # 1. good round trip
    with tempfile.TemporaryDirectory(prefix="robomimic_selftest_") as t:
        tmp = Path(t)
        dl, rows = setup(tmp)
        with contextlib.redirect_stdout(io.StringIO()):
            assert run_build(tmp, dl) == 0, "build failed on good synthetic input"
        index = [json.loads(x) for x in (tmp / "index" / rs.DATASET_ID / "samples.jsonl").read_text().splitlines()]
        assert len(index) == 6, f"expected 6 samples (2 MH duplicates dropped), got {len(index)}"
        # byte-exact check of the PH demos against the synthetic values
        _, ph_states = make_file("Lift", 6, 4, seed0=0)
        for i, st in enumerate(ph_states):
            got = (tmp / f"samples/{rs.DATASET_ID}/lift_states_f64/ph_demo_{i:04d}.bin").read_bytes()
            assert got == struct.pack(f"<{len(st)}d", *st), f"ph demo {i} not byte-exact"
        summary = json.loads((tmp / "filtered" / rs.DATASET_ID / "build_summary.json").read_text())
        ser = summary["series"]["lift_states_f64"]
        assert len(ser["dropped_duplicates"]) == 2 and ser["always_zero_columns"] == [5], ser
        # manifest for verify
        total = sum(r["sample_size_bytes"] for r in index)
        man = tmp / "manifest.toml"
        man.write_text(f'[[series]]\nid = "lift_states_f64"\nsample_count = 6\ntotal_size_bytes = {total}\n')
        vargs = ["verify", "--downloads", str(dl), "--files-tsv", str(tmp / "files.tsv"), "--data-root", str(tmp),
                 "--manifest", str(man)]
        with contextlib.redirect_stdout(io.StringIO()):
            assert rs.main(vargs) == 0, "verify failed on good synthetic output"
        # verify tamper cases
        sample = tmp / f"samples/{rs.DATASET_ID}/lift_states_f64/ph_demo_0001.bin"
        orig = sample.read_bytes()
        tampers = {
            "flipped byte": lambda: sample.write_bytes(orig[:-1] + bytes([orig[-1] ^ 1])),
            "orphan file": lambda: (tmp / f"samples/{rs.DATASET_ID}/lift_states_f64/extra.bin").write_bytes(orig),
            "manifest count": lambda: man.write_text(
                f'[[series]]\nid = "lift_states_f64"\nsample_count = 7\ntotal_size_bytes = {total}\n'),
        }
        for name, act in tampers.items():
            act()
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = rs.main(vargs)
            if rc == 0:
                print(f"SELFTEST FAIL: verify accepted tamper '{name}'")
                failures += 1
            sample.write_bytes(orig)
            (tmp / f"samples/{rs.DATASET_ID}/lift_states_f64/extra.bin").unlink(missing_ok=True)
            man.write_text(f'[[series]]\nid = "lift_states_f64"\nsample_count = 6\ntotal_size_bytes = {total}\n')
    # 2. build rejection cases
    cases = ["chunked", "filter", "f4", "be", "dim", "nan", "time", "num_samples", "actions", "env", "total"]
    for case in cases:
        with tempfile.TemporaryDirectory(prefix="robomimic_selftest_") as t:
            tmp = Path(t)
            dl, _ = setup(tmp, mutate_ph=case)
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                rc = run_build(tmp, dl)
            if rc == 0:
                print(f"SELFTEST FAIL: build accepted mutation '{case}'")
                failures += 1
    # 3. reader-level checks
    blob, _ = make_file("Lift", 6, 2)
    r = rh.Reader(lambda a, n: blob[a:a + n], len(blob))
    links = r.group_links(r.superblock())
    assert sorted(links) == ["data", "mask"], links
    attrs = r.attributes(links["data"])
    assert json.loads(attrs["env_args"])["env_name"] == "Lift" and attrs["total"] == 11, attrs
    bad = bytearray(blob)
    bad[8] = 2  # superblock version 2 is out of scope for this walker
    try:
        rh.Reader(lambda a, n: bytes(bad[a:a + n]), len(bad)).superblock()
        print("SELFTEST FAIL: superblock v2 accepted")
        failures += 1
    except rh.H5Error:
        pass
    if failures:
        print(f"selftest FAILED ({failures})")
        return 1
    print(f"selftest ok: round trip byte-exact, 2 duplicates dropped, {len(cases)} build rejections, 3 verify tampers")
    return 0


if __name__ == "__main__":
    sys.exit(main())
