#!/usr/bin/env python3
"""Qwen3-30B-A3B MoE routing traces (whitebadlabs/moe-routing-traces, qwen3moe_v1).

Subcommands:
  validate  structural check of the downloaded npz/json/README (used by download.sh)
  build     decode ids_<r>_prefill / ids_<r>_decode NPY members -> one uint8 sample per request
  verify    independent re-derivation with a hand-written ZIP/zip64 reader, then byte comparison
  selftest  synthetic npz round-trip through both decoders

Pure standard library. No numpy.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import re
import struct
import sys
import tempfile
import zipfile
from array import array
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_whitebadlabs_qwen3_30b_a3b_moe_routing_expert_ids_u8"
SERIES_ID = "qwen3_30b_a3b_routed_expert_ids_u8"
MODEL = "Qwen3-30B-A3B"
NUM_EXPERTS = 128
TOP_K = 8
N_LAYERS = 48
ROW_VALUES = N_LAYERS * TOP_K
EXPECTED_REQUESTS = 1200
EXPECTED_MEMBERS = 2387
EXPECTED_TOTAL_ROWS = 599982
EXPECTED_PREFILL_ROWS = 342464
EXPECTED_DECODE_ROWS = 257518
EXPECTED_TOTAL_VALUES = EXPECTED_TOTAL_ROWS * ROW_VALUES  # 230,393,088
MEMBER_RE = re.compile(r"^ids_(\d+)_(prefill|decode)\.npy$")


# ---------------------------------------------------------------- shared helpers

def parse_npy(blob: bytes, name: str) -> tuple[tuple[int, ...], bytes]:
    """Parse an NPY v1/v2/v3 blob; return (shape, raw payload). Enforces <u2, C order."""
    if blob[:6] != b"\x93NUMPY":
        raise SystemExit(f"{name}: bad NPY magic")
    major = blob[6]
    if major == 1:
        hlen = struct.unpack("<H", blob[8:10])[0]
        start = 10
    elif major in (2, 3):
        hlen = struct.unpack("<I", blob[8:12])[0]
        start = 12
    else:
        raise SystemExit(f"{name}: unsupported NPY version {major}")
    header_text = blob[start:start + hlen].decode("latin1" if major < 3 else "utf-8")
    header = ast.literal_eval(header_text)
    if not isinstance(header, dict):
        raise SystemExit(f"{name}: NPY header is not a dict")
    if header.get("descr") != "<u2":
        raise SystemExit(f"{name}: descr {header.get('descr')!r} != '<u2'")
    if header.get("fortran_order") is not False:
        raise SystemExit(f"{name}: fortran_order must be False")
    shape = tuple(header.get("shape", ()))
    if len(shape) != 3 or shape[1] != N_LAYERS or shape[2] != TOP_K or shape[0] < 0:
        raise SystemExit(f"{name}: shape {shape} != (rows, {N_LAYERS}, {TOP_K})")
    payload = blob[start + hlen:]
    if len(payload) != shape[0] * ROW_VALUES * 2:
        raise SystemExit(f"{name}: payload {len(payload)} bytes != rows*{ROW_VALUES}*2")
    return shape, payload


def u16le_to_u8(payload: bytes, name: str) -> bytes:
    """Decode little-endian uint16, assert < NUM_EXPERTS, narrow losslessly to uint8."""
    values = array("H")
    values.frombytes(payload)
    if sys.byteorder == "big":
        values.byteswap()
    if values and max(values) >= NUM_EXPERTS:
        raise SystemExit(f"{name}: expert id {max(values)} >= {NUM_EXPERTS}")
    return array("B", values).tobytes()


def check_distinct_picks(data: bytes, name: str) -> None:
    """Every (token, layer) group of TOP_K picks must name TOP_K distinct experts."""
    for off in range(0, len(data), TOP_K):
        if len(set(data[off:off + TOP_K])) != TOP_K:
            raise SystemExit(f"{name}: duplicate expert within top-{TOP_K} group at value offset {off}")


def load_meta(json_path: Path) -> dict:
    meta = json.loads(json_path.read_text(encoding="utf-8"))
    problems = []
    if meta.get("model") != MODEL:
        problems.append(f"model {meta.get('model')!r}")
    if meta.get("num_experts") != NUM_EXPERTS:
        problems.append(f"num_experts {meta.get('num_experts')!r}")
    if meta.get("top_k") != TOP_K:
        problems.append(f"top_k {meta.get('top_k')!r}")
    if meta.get("moe_layers") != list(range(N_LAYERS)):
        problems.append("moe_layers is not 0..47")
    if meta.get("rows_check_failures") != 0:
        problems.append(f"rows_check_failures {meta.get('rows_check_failures')!r}")
    reqs = meta.get("requests", [])
    if len(reqs) != EXPECTED_REQUESTS or [r.get("req") for r in reqs] != list(range(EXPECTED_REQUESTS)):
        problems.append("requests are not exactly req 0..1199 in order")
    if sum(int(r.get("routed_rows", -1)) for r in reqs) != EXPECTED_TOTAL_ROWS:
        problems.append("routed_rows do not sum to 599982")
    if problems:
        raise SystemExit("json metadata invalid: " + "; ".join(problems))
    return meta


def expected_rows(req: dict) -> tuple[int, int]:
    """Prefill rows = prompt tokens; decode rows = completion tokens - 1 (last token is never routed)."""
    return int(req["prompt_tokens"]), int(req["completion_tokens"]) - 1


# ---------------------------------------------------------------- validate

def cmd_validate(args: argparse.Namespace) -> None:
    readme = Path(args.readme).read_text(encoding="utf-8")
    for needle in ("license: cc-by-4.0", "CC-BY-4.0 for the traces", "Qwen3-30B-A3B", "qwen3moe_v1.npz"):
        if needle not in readme:
            raise SystemExit(f"README lacks expected text {needle!r}")
    meta = load_meta(Path(args.json))
    with zipfile.ZipFile(args.npz) as zf:
        infos = zf.infolist()
        if len(infos) != EXPECTED_MEMBERS:
            raise SystemExit(f"npz has {len(infos)} members, expected {EXPECTED_MEMBERS}")
        names = set()
        for info in infos:
            if info.compress_type != zipfile.ZIP_STORED:
                raise SystemExit(f"{info.filename}: compression method {info.compress_type} is not STORED")
            if not MEMBER_RE.match(info.filename):
                raise SystemExit(f"unexpected npz member {info.filename!r}")
            if (info.file_size - 128) % (ROW_VALUES * 2) != 0:
                raise SystemExit(f"{info.filename}: size {info.file_size} not 128 + k*{ROW_VALUES * 2}")
            names.add(info.filename)
        rows = 0
        for req in meta["requests"]:
            r = req["req"]
            if f"ids_{r}_prefill.npy" not in names:
                raise SystemExit(f"missing ids_{r}_prefill.npy")
            if f"ids_{r}_decode.npy" not in names and expected_rows(req)[1] != 0:
                raise SystemExit(f"missing ids_{r}_decode.npy for a request with decode rows")
        for info in infos:
            rows += (info.file_size - 128) // (ROW_VALUES * 2)
        if rows != EXPECTED_TOTAL_ROWS:
            raise SystemExit(f"central directory rows {rows} != {EXPECTED_TOTAL_ROWS}")
    print(f"npz_structure_ok members={len(infos)} stored=all rows={rows} requests={len(meta['requests'])}")


# ---------------------------------------------------------------- build

def build_request(zf: zipfile.ZipFile, names: set[str], req: dict) -> tuple[bytes, int, int]:
    r = req["req"]
    exp_pre, exp_dec = expected_rows(req)
    parts = []
    rows = []
    for phase, expected in (("prefill", exp_pre), ("decode", exp_dec)):
        name = f"ids_{r}_{phase}.npy"
        if name not in names:
            if expected != 0:
                raise SystemExit(f"{name}: missing but {expected} rows expected")
            rows.append(0)
            continue
        shape, payload = parse_npy(zf.read(name), name)
        if shape[0] != expected:
            raise SystemExit(f"{name}: {shape[0]} rows, expected {expected}")
        data = u16le_to_u8(payload, name)
        check_distinct_picks(data, name)
        parts.append(data)
        rows.append(shape[0])
    if rows[0] + rows[1] != int(req["routed_rows"]):
        raise SystemExit(f"req {r}: rows {rows} do not sum to routed_rows {req['routed_rows']}")
    return b"".join(parts), rows[0], rows[1]


def cmd_build(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    meta = load_meta(Path(args.json))
    out_dir = Path(args.samples_dir) / SERIES_ID
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_path = Path(args.index)
    index_path.parent.mkdir(parents=True, exist_ok=True)
    stats_path = Path(args.stats)
    stats_path.parent.mkdir(parents=True, exist_ok=True)

    hist = [0] * 256
    total_values = 0
    pre_total = dec_total = 0
    agg = hashlib.sha256()
    rows_out = []
    with zipfile.ZipFile(args.npz) as zf:
        for info in zf.infolist():
            if info.compress_type != zipfile.ZIP_STORED:
                raise SystemExit(f"{info.filename}: not STORED")
        names = set(zf.namelist())
        for req in meta["requests"]:
            data, n_pre, n_dec = build_request(zf, names, req)
            r = req["req"]
            path = out_dir / f"req_{r:04d}.bin"
            path.write_bytes(data)
            digest = hashlib.sha256(data).hexdigest()
            agg.update(digest.encode())
            for v, c in Counter(data).items():
                hist[v] += c
            total_values += len(data)
            pre_total += n_pre
            dec_total += n_dec
            rows_out.append({
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": str(path.resolve().relative_to(data_root)),
                "numeric_kind": "uint",
                "bit_width": 8,
                "endianness": "little",
                "element_size_bytes": 1,
                "sample_size_bytes": len(data),
                "value_count": len(data),
                "min": min(data),
                "max": max(data),
                "sha256": digest,
                "request": r,
                "prompt_id": req["prompt_id"],
                "domain": req["domain"],
                "split": req["split"],
                "prompt_tokens": req["prompt_tokens"],
                "completion_tokens": req["completion_tokens"],
                "prefill_rows": n_pre,
                "decode_rows": n_dec,
                "shape": [n_pre + n_dec, N_LAYERS, TOP_K],
            })
    if pre_total != EXPECTED_PREFILL_ROWS or dec_total != EXPECTED_DECODE_ROWS:
        raise SystemExit(f"row totals prefill={pre_total} decode={dec_total} differ from pinned totals")
    if total_values != EXPECTED_TOTAL_VALUES:
        raise SystemExit(f"total values {total_values} != {EXPECTED_TOTAL_VALUES}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows_out:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    sizes = sorted(r["value_count"] for r in rows_out)
    stats = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "samples": len(rows_out),
        "total_values": total_values,
        "prefill_rows": pre_total,
        "decode_rows": dec_total,
        "requests_without_decode_member": sum(1 for r in rows_out if r["decode_rows"] == 0),
        "min_sample_values": sizes[0],
        "median_sample_values": sizes[len(sizes) // 2],
        "max_sample_values": sizes[-1],
        "distinct_expert_ids": sum(1 for c in hist if c),
        "histogram": hist[:NUM_EXPERTS],
        "aggregate_sha256": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: v for k, v in stats.items() if k != "histogram"}, indent=2))


# ---------------------------------------------------------------- independent ZIP reader (verify)

class RawZip:
    """Minimal hand-written ZIP / zip64 reader (STORED members only)."""

    def __init__(self, path: Path):
        self.fh = path.open("rb")
        self.fh.seek(0, 2)
        size = self.fh.tell()
        tail_len = min(size, 65557)
        self.fh.seek(size - tail_len)
        tail = self.fh.read(tail_len)
        pos = tail.rfind(b"PK\x05\x06")
        if pos < 0:
            raise SystemExit("verify: no ZIP end-of-central-directory record")
        _, _, _, _, count, cd_size, cd_off, _ = struct.unpack("<IHHHHIIH", tail[pos:pos + 22])
        if count == 0xFFFF or cd_off == 0xFFFFFFFF:
            loc = tail.rfind(b"PK\x06\x07")
            if loc < 0:
                raise SystemExit("verify: zip64 locator missing")
            z64_off = struct.unpack("<Q", tail[loc + 8:loc + 16])[0]
            self.fh.seek(z64_off)
            rec = self.fh.read(56)
            _, _, _, _, _, _, _, count, cd_size, cd_off = struct.unpack("<IQHHIIQQQQ", rec)
        self.fh.seek(cd_off)
        cd = self.fh.read(cd_size)
        self.members: dict[str, tuple[int, int, int]] = {}
        p = 0
        for _ in range(count):
            h = struct.unpack("<IHHHHHHIIIHHHHHII", cd[p:p + 46])
            if h[0] != 0x02014B50:
                raise SystemExit("verify: bad central directory signature")
            method, crc, csize, usize, fl, el, cl, lho = h[4], h[7], h[8], h[9], h[10], h[11], h[12], h[16]
            name = cd[p + 46:p + 46 + fl].decode("utf-8")
            extra = cd[p + 46 + fl:p + 46 + fl + el]
            q = 0
            while q + 4 <= len(extra):
                hid, sz = struct.unpack("<HH", extra[q:q + 4])
                if hid == 1:
                    vals = extra[q + 4:q + 4 + sz]
                    j = 0
                    if usize == 0xFFFFFFFF:
                        usize = struct.unpack("<Q", vals[j:j + 8])[0]; j += 8
                    if csize == 0xFFFFFFFF:
                        csize = struct.unpack("<Q", vals[j:j + 8])[0]; j += 8
                    if lho == 0xFFFFFFFF:
                        lho = struct.unpack("<Q", vals[j:j + 8])[0]; j += 8
                q += 4 + sz
            if method != 0 or csize != usize:
                raise SystemExit(f"verify: {name} is not STORED")
            self.members[name] = (lho, usize, crc)
            p += 46 + fl + el + cl

    def read(self, name: str) -> bytes:
        import zlib
        lho, usize, crc = self.members[name]
        self.fh.seek(lho)
        h = struct.unpack("<IHHHHHIIIHH", self.fh.read(30))
        if h[0] != 0x04034B50:
            raise SystemExit(f"verify: bad local header for {name}")
        self.fh.seek(lho + 30 + h[9] + h[10])
        data = self.fh.read(usize)
        if len(data) != usize or (zlib.crc32(data) & 0xFFFFFFFF) != crc:
            raise SystemExit(f"verify: CRC/size mismatch for {name}")
        return data


def cmd_verify(args: argparse.Namespace) -> None:
    data_root = Path(args.data_root).resolve()
    meta = load_meta(Path(args.json))
    manifest_text = Path(args.manifest).read_text(encoding="utf-8")
    try:
        import tomllib
        manifest = tomllib.loads(manifest_text)
        series = [s for s in manifest["series"] if s["id"] == SERIES_ID][0]
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"verify: cannot read manifest series: {exc}")
    rz = RawZip(Path(args.npz))
    if len(rz.members) != EXPECTED_MEMBERS:
        raise SystemExit(f"verify: {len(rz.members)} members != {EXPECTED_MEMBERS}")
    rows = [json.loads(line) for line in Path(args.index).read_text(encoding="utf-8").splitlines() if line.strip()]
    if len(rows) != EXPECTED_REQUESTS:
        raise SystemExit(f"verify: index has {len(rows)} rows, expected {EXPECTED_REQUESTS}")
    out_dir = Path(args.samples_dir) / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.glob("*"))
    if on_disk != [f"req_{r:04d}.bin" for r in range(EXPECTED_REQUESTS)]:
        raise SystemExit("verify: sample directory does not hold exactly req_0000..req_1199.bin")
    total = 0
    distinct = set()
    hashes = set()
    for req, row in zip(meta["requests"], rows):
        r = req["req"]
        exp_pre, exp_dec = expected_rows(req)
        expected = []
        for phase, n in (("prefill", exp_pre), ("decode", exp_dec)):
            name = f"ids_{r}_{phase}.npy"
            if name not in rz.members:
                if n != 0:
                    raise SystemExit(f"verify: {name} missing")
                continue
            blob = rz.read(name)
            # independent NPY decode: fixed v1 header, struct-based little-endian unpack
            if blob[:8] != b"\x93NUMPY\x01\x00":
                raise SystemExit(f"verify: {name} is not NPY v1.0")
            hlen = struct.unpack("<H", blob[8:10])[0]
            hdr = blob[10:10 + hlen].decode("latin1")
            want = f"{{'descr': '<u2', 'fortran_order': False, 'shape': ({n}, {N_LAYERS}, {TOP_K}), }}"
            if not hdr.startswith(want):
                raise SystemExit(f"verify: {name} header {hdr.strip()!r} != {want!r}")
            body = blob[10 + hlen:]
            vals = struct.unpack(f"<{n * ROW_VALUES}H", body)
            if vals and max(vals) >= NUM_EXPERTS:
                raise SystemExit(f"verify: {name} expert id out of range")
            expected.append(bytes(vals))
        exp_bytes = b"".join(expected)
        if len(exp_bytes) != int(req["routed_rows"]) * ROW_VALUES:
            raise SystemExit(f"verify: req {r} value count != routed_rows*{ROW_VALUES}")
        path = data_root / row["sample_path"]
        got = path.read_bytes()
        if got != exp_bytes:
            raise SystemExit(f"verify: {path.name} differs from independent re-derivation")
        check_distinct_picks(got, path.name)
        if len(set(got)) < 16:
            raise SystemExit(f"verify: {path.name} is degenerate ({len(set(got))} distinct ids)")
        h = hashlib.sha256(got).hexdigest()
        if h in hashes:
            raise SystemExit(f"verify: {path.name} duplicates another sample")
        hashes.add(h)
        checks = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": len(got),
            "value_count": len(got), "min": min(got), "max": max(got), "sha256": h, "request": r,
            "prefill_rows": exp_pre, "decode_rows": exp_dec,
        }
        for key, value in checks.items():
            if row.get(key) != value:
                raise SystemExit(f"verify: index row {r} field {key}={row.get(key)!r} != {value!r}")
        total += len(got)
        distinct.update(got)
    if total != EXPECTED_TOTAL_VALUES:
        raise SystemExit(f"verify: total values {total} != {EXPECTED_TOTAL_VALUES}")
    if distinct != set(range(NUM_EXPERTS)):
        raise SystemExit("verify: expert alphabet is not exactly 0..127")
    if series.get("sample_count") != EXPECTED_REQUESTS or series.get("total_size_bytes") != total:
        raise SystemExit("verify: manifest sample_count/total_size_bytes disagree with output")
    sizes = sorted(r["value_count"] for r in rows)
    print(f"verify_ok samples={len(rows)} total_values={total} median_values={sizes[len(sizes) // 2]} "
          f"min_values={sizes[0]} distinct_ids={len(distinct)}")


# ---------------------------------------------------------------- selftest

def make_npy(rows: list[list[list[int]]]) -> bytes:
    n = len(rows)
    header = f"{{'descr': '<u2', 'fortran_order': False, 'shape': ({n}, {N_LAYERS}, {TOP_K}), }}"
    pad = 64 - ((10 + len(header) + 1) % 64)
    header = header + " " * pad + "\n"
    flat = [v for tok in rows for layer in tok for v in layer]
    return b"\x93NUMPY\x01\x00" + struct.pack("<H", len(header)) + header.encode("latin1") + struct.pack(f"<{len(flat)}H", *flat)


def cmd_selftest(_args: argparse.Namespace) -> None:
    import random
    rng = random.Random(7)

    def tok():
        return [rng.sample(range(NUM_EXPERTS), TOP_K) for _ in range(N_LAYERS)]

    reqs = [
        {"req": 0, "prompt_tokens": 3, "completion_tokens": 3, "routed_rows": 5},
        {"req": 1, "prompt_tokens": 2, "completion_tokens": 1, "routed_rows": 2},  # no decode member
    ]
    arrays = {
        "ids_0_prefill.npy": [tok() for _ in range(3)],
        "ids_0_decode.npy": [tok() for _ in range(2)],
        "ids_1_prefill.npy": [tok() for _ in range(2)],
    }
    with tempfile.TemporaryDirectory() as td:
        npz = Path(td) / "t.npz"
        with zipfile.ZipFile(npz, "w", compression=zipfile.ZIP_STORED) as zf:
            for name, rows in arrays.items():
                with zf.open(name, "w", force_zip64=True) as fh:
                    fh.write(make_npy(rows))
        with zipfile.ZipFile(npz) as zf:
            names = set(zf.namelist())
            for req in reqs:
                data, _, _ = build_request(zf, names, req)
                exp = bytes(v for key in (f"ids_{req['req']}_prefill.npy", f"ids_{req['req']}_decode.npy")
                            for tok_ in arrays.get(key, []) for layer in tok_ for v in layer)
                assert data == exp, "zipfile decoder mismatch"
        rz = RawZip(npz)
        for name, rows in arrays.items():
            blob = rz.read(name)
            shape, payload = parse_npy(blob, name)
            assert shape == (len(rows), N_LAYERS, TOP_K)
            flat = [v for t in rows for layer in t for v in layer]
            assert list(struct.unpack(f"<{len(flat)}H", payload)) == flat
        # negative tests
        bad = bytearray(make_npy(arrays["ids_1_prefill.npy"]))
        bad[-2:] = struct.pack("<H", 200)
        try:
            u16le_to_u8(parse_npy(bytes(bad), "bad")[1], "bad")
            raise AssertionError("out-of-range id accepted")
        except SystemExit:
            pass
        dup = arrays["ids_1_prefill.npy"][0][0][:]
        dup[1] = dup[0]
        try:
            check_distinct_picks(bytes(dup), "dup")
            raise AssertionError("duplicate pick accepted")
        except SystemExit:
            pass
    print("selftest_ok")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("--npz", required=True)
    v.add_argument("--json", required=True)
    v.add_argument("--readme", required=True)
    for name in ("build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--npz", required=True)
        p.add_argument("--json", required=True)
        p.add_argument("--samples-dir", required=True)
        p.add_argument("--index", required=True)
        p.add_argument("--stats", required=True)
        p.add_argument("--data-root", required=True)
        if name == "verify":
            p.add_argument("--manifest", required=True)
    sub.add_parser("selftest")
    args = ap.parse_args()
    {"validate": cmd_validate, "build": cmd_build, "verify": cmd_verify, "selftest": cmd_selftest}[args.cmd](args)


if __name__ == "__main__":
    main()
