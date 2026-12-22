#!/usr/bin/env python3
"""Legacy llama.cpp .imatrix parser, validator, builder and verifier.

Legacy llama-imatrix binary layout (all little-endian, written by
tools/imatrix/imatrix.cpp save_imatrix_legacy / pre-GGUF save_imatrix):

    int32  n_entries
    repeat n_entries:
        int32   name_len
        char    name[name_len]          tensor name, e.g. "blk.0.attn_q.weight"
        int32   ncall                   number of chunks accumulated
        int32   nval                    number of input channels (row length)
        float32 values[nval]            (sum_sq / count) * ncall, per channel
    int32  last_call                    chunk count of the run
    int32  dataset_len
    char   dataset[dataset_len]         calibration file name

The newer GGUF-container imatrix (magic "GGUF") is rejected. A file whose
entry walk does not end exactly at the end of the trailer is rejected.

Primary output per file: the concatenation of every entry's float32 values,
in stored order, copied byte-for-byte (no division by ncall, no dedupe).

Pure standard library. Subcommands: selftest, validate, build, verify.
"""
from __future__ import annotations

import argparse
import array
import hashlib
import json
import os
import struct
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hf_bartowski_llamacpp_imatrix_activation_sumsq_f32"
SERIES_ID = "imatrix_activation_sumsq_f32"
FINITE_POSITIVE_LIMIT = 0x7F800000  # uint32 bit patterns below this, sign clear => finite and >= +0.0
MAX_ENTRIES = 100_000
MAX_NAME = 512
MAX_NVAL = 1 << 22
MAX_DATASET_NAME = 4096

if sys.byteorder != "little":  # array('I') views below assume a little-endian host
    raise SystemExit("this script requires a little-endian host")


class ImatrixError(ValueError):
    pass


# --------------------------------------------------------------------------
# Build-side parser
# --------------------------------------------------------------------------

def parse_legacy(buf: bytes) -> dict:
    """Walk a legacy imatrix buffer. Returns entries with value byte spans."""
    n = len(buf)
    if n < 4:
        raise ImatrixError("file shorter than 4 bytes")
    if buf[:4] == b"GGUF":
        raise ImatrixError("GGUF-container imatrix (new format) rejected")
    off = 0

    def i32() -> int:
        nonlocal off
        if off + 4 > n:
            raise ImatrixError(f"truncated int32 at offset {off}")
        (v,) = struct.unpack_from("<i", buf, off)
        off += 4
        return v

    n_entries = i32()
    if not 1 <= n_entries <= MAX_ENTRIES:
        raise ImatrixError(f"implausible n_entries {n_entries}")
    entries = []
    names = set()
    for k in range(n_entries):
        name_len = i32()
        if not 1 <= name_len <= MAX_NAME or off + name_len > n:
            raise ImatrixError(f"entry {k}: bad name_len {name_len}")
        raw = buf[off:off + name_len]
        off += name_len
        try:
            name = raw.decode("ascii")
        except UnicodeDecodeError as exc:
            raise ImatrixError(f"entry {k}: non-ascii name") from exc
        if not name.isprintable():
            raise ImatrixError(f"entry {k}: non-printable name {name!r}")
        if name in names:
            raise ImatrixError(f"entry {k}: duplicate name {name}")
        if "_exps" in name or ".ffn_gate_inp" in name:
            raise ImatrixError(f"entry {k}: MoE expert tensor {name} (dense models only)")
        names.add(name)
        ncall = i32()
        nval = i32()
        if ncall < 0:
            raise ImatrixError(f"entry {name}: negative ncall {ncall}")
        if not 1 <= nval <= MAX_NVAL:
            raise ImatrixError(f"entry {name}: bad nval {nval}")
        start = off
        off += 4 * nval
        if off > n:
            raise ImatrixError(f"entry {name}: values run past end of file")
        entries.append({"name": name, "ncall": ncall, "nval": nval, "start": start, "end": off})
    last_call = i32()
    dlen = i32()
    if last_call < 0:
        raise ImatrixError(f"negative last_call {last_call}")
    if not 0 <= dlen <= MAX_DATASET_NAME:
        raise ImatrixError(f"bad dataset-name length {dlen}")
    if off + dlen != n:
        raise ImatrixError(
            f"entry walk does not end at the trailer: walk+trailer={off + dlen}, file={n}")
    dataset = buf[off:off + dlen].decode("utf-8", errors="replace")
    return {"n_entries": n_entries, "entries": entries, "last_call": last_call, "dataset": dataset}


def check_values(buf: bytes, parsed: dict) -> dict:
    """Reject NaN, Inf, negatives and -0.0; return value statistics."""
    total = 0
    zeros = 0
    zero_entries = 0
    lo = None
    hi = None
    for e in parsed["entries"]:
        u = array.array("I")
        u.frombytes(buf[e["start"]:e["end"]])
        mx = max(u)
        if mx >= FINITE_POSITIVE_LIMIT:
            # find the first offender for the message
            for i, bits in enumerate(u):
                if bits >= FINITE_POSITIVE_LIMIT:
                    (val,) = struct.unpack("<f", struct.pack("<I", bits))
                    raise ImatrixError(
                        f"entry {e['name']}: invalid value {val!r} (bits 0x{bits:08x}) at index {i}")
        mn = min(u)
        z = u.count(0)
        zeros += z
        if z == len(u):
            zero_entries += 1
        total += len(u)
        lo = mn if lo is None else min(lo, mn)
        hi = mx if hi is None else max(hi, mx)
    return {
        "value_count": total,
        "zero_count": zeros,
        "all_zero_entries": zero_entries,
        # non-negative finite float32 order == uint32 bit-pattern order
        "min": struct.unpack("<f", struct.pack("<I", lo))[0],
        "max": struct.unpack("<f", struct.pack("<I", hi))[0],
    }


def validate_file(path: Path) -> dict:
    buf = path.read_bytes()
    parsed = parse_legacy(buf)
    stats = check_values(buf, parsed)
    return {"parsed": parsed, "stats": stats, "bytes": len(buf)}


# --------------------------------------------------------------------------
# Resources
# --------------------------------------------------------------------------

def read_resources(path: Path) -> list[dict]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    rows = []
    for line in lines[1:]:
        if not line.strip():
            continue
        vals = line.split("\t")
        if len(vals) != len(header):
            raise SystemExit(f"bad resources line: {line!r}")
        rows.append(dict(zip(header, vals)))
    return rows


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------------
# Self-test on synthetic inputs
# --------------------------------------------------------------------------

def _synth(entries, last_call=128, dataset=b"calibration_datav3.txt", n_override=None) -> bytes:
    out = bytearray(struct.pack("<i", len(entries) if n_override is None else n_override))
    for name, ncall, vals in entries:
        nb = name.encode()
        out += struct.pack("<i", len(nb)) + nb + struct.pack("<ii", ncall, len(vals))
        out += struct.pack(f"<{len(vals)}f", *vals)
    out += struct.pack("<ii", last_call, len(dataset)) + dataset
    return bytes(out)


def selftest() -> None:
    good_entries = [
        ("blk.0.attn_q.weight", 128, [1.5, 2.25, 1e-5, 3.0e6]),
        ("blk.0.attn_k.weight", 128, [1.5, 2.25, 1e-5, 3.0e6]),
        ("blk.0.ffn_down.weight", 127, [0.0, 7.0, 8.5, 9.75, 10.0, 11.0]),
    ]
    buf = _synth(good_entries)
    p = parse_legacy(buf)
    s = check_values(buf, p)
    assert p["n_entries"] == 3 and p["last_call"] == 128 and p["dataset"] == "calibration_datav3.txt"
    assert [e["nval"] for e in p["entries"]] == [4, 4, 6]
    assert [e["ncall"] for e in p["entries"]] == [128, 128, 127]
    payload = b"".join(buf[e["start"]:e["end"]] for e in p["entries"])
    ref = struct.pack("<14f", *(v for _, _, vs in good_entries for v in vs))
    assert payload == ref, "payload bytes differ from reference"
    assert s["value_count"] == 14 and s["zero_count"] == 1
    assert s["min"] == 0.0 and s["max"] == struct.unpack("<f", struct.pack("<f", 3.0e6))[0]

    def must_fail(b: bytes, why: str) -> None:
        try:
            pp = parse_legacy(b)
            check_values(b, pp)
        except ImatrixError:
            return
        raise AssertionError(f"selftest: {why} was accepted")

    must_fail(b"GGUF" + buf[4:], "GGUF magic")
    must_fail(buf[:-1], "truncated trailer")
    must_fail(buf + b"\0", "trailing garbage")
    must_fail(buf[:40], "truncated entry")
    must_fail(_synth(good_entries, n_override=4), "n_entries too large")
    must_fail(_synth(good_entries, n_override=2), "n_entries too small")
    must_fail(_synth([("blk.0.x.weight", 1, [1.0, float("nan")])]), "NaN")
    must_fail(_synth([("blk.0.x.weight", 1, [1.0, float("inf")])]), "Inf")
    must_fail(_synth([("blk.0.x.weight", 1, [1.0, -2.0])]), "negative")
    must_fail(_synth([("blk.0.x.weight", 1, [1.0, -0.0])]), "negative zero")
    must_fail(_synth([("blk.0.ffn_up_exps.weight", 1, [1.0])]), "MoE expert tensor")
    must_fail(_synth([("a.weight", 1, [1.0]), ("a.weight", 1, [1.0])]), "duplicate names")
    print("selftest ok")


# --------------------------------------------------------------------------
# Build
# --------------------------------------------------------------------------

def cmd_build(a) -> None:
    data_root = Path(a.data_root)
    resources = read_resources(Path(a.resources))
    dl = Path(a.downloads)
    sample_dir = data_root / "samples" / DATASET_ID / SERIES_ID
    entries_dir = data_root / "filtered" / DATASET_ID / "entries"
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    stats_path = data_root / "filtered" / DATASET_ID / "build_stats.json"
    for d in (sample_dir, entries_dir, index_path.parent):
        d.mkdir(parents=True, exist_ok=True)
    for old in sample_dir.glob("*.bin"):
        old.unlink()
    for old in entries_dir.glob("*.tsv"):
        old.unlink()
    rows = []
    agg = hashlib.sha256()
    for r in resources:
        src = dl / "imatrix" / r["imatrix_file"]
        if not src.is_file():
            raise SystemExit(f"missing local download {src}; run download.sh")
        buf = src.read_bytes()
        if len(buf) != int(r["imatrix_bytes"]) or hashlib.sha256(buf).hexdigest() != r["imatrix_sha256"]:
            raise SystemExit(f"{src}: size/sha256 differ from pinned resource")
        parsed = parse_legacy(buf)
        st = check_values(buf, parsed)
        payload = b"".join(buf[e["start"]:e["end"]] for e in parsed["entries"])
        assert len(payload) == 4 * st["value_count"]
        out = sample_dir / f"{r['sample_id']}.bin"
        tmp = out.with_suffix(".bin.tmp")
        tmp.write_bytes(payload)
        os.replace(tmp, out)
        digest = hashlib.sha256(payload).hexdigest()
        agg.update(digest.encode())
        with (entries_dir / f"{r['sample_id']}.tsv").open("w", encoding="utf-8") as fh:
            fh.write("entry_index\tname\tncall\tnval\tvalue_offset\n")
            voff = 0
            for k, e in enumerate(parsed["entries"]):
                fh.write(f"{k}\t{e['name']}\t{e['ncall']}\t{e['nval']}\t{voff}\n")
                voff += e["nval"]
        ncalls = sorted({e["ncall"] for e in parsed["entries"]})
        distinct = len(set(array.array("I", payload)))
        row = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_id": r["sample_id"],
            "sample_path": str(out.relative_to(data_root)),
            "numeric_kind": "float",
            "bit_width": 32,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 4,
            "sample_size_bytes": len(payload),
            "value_count": st["value_count"],
            "min": st["min"],
            "max": st["max"],
            "zero_count": st["zero_count"],
            "all_zero_entries": st["all_zero_entries"],
            "distinct_values": distinct,
            "sha256": digest,
            "n_entries": parsed["n_entries"],
            "ncall_min": ncalls[0],
            "ncall_max": ncalls[-1],
            "last_call": parsed["last_call"],
            "calibration_dataset_name": parsed["dataset"],
            "source_repo": r["repo"],
            "source_revision": r["revision"],
            "source_file": r["imatrix_file"],
            "source_bytes": int(r["imatrix_bytes"]),
            "source_sha256": r["imatrix_sha256"],
            "license": r["license"],
            "base_model": r["base_repo"],
            "base_model_revision": r["base_revision"],
            "base_model_license": r["base_license"],
            "entries_table": str((entries_dir / f"{r['sample_id']}.tsv").relative_to(data_root)),
        }
        rows.append(row)
        print(f"sample {r['sample_id']}: entries={parsed['n_entries']} values={st['value_count']} "
              f"min={st['min']:.4g} max={st['max']:.4g} zeros={st['zero_count']} "
              f"zero_entries={st['all_zero_entries']} distinct={distinct} ncall={ncalls[0]}..{ncalls[-1]} "
              f"last_call={parsed['last_call']} dataset={parsed['dataset']!r}")
    with index_path.open("w", encoding="utf-8") as fh:
        for row in rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    values = [r["value_count"] for r in rows]
    stats = {
        "sample_count": len(rows),
        "total_values": sum(values),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "median_values": sorted(values)[len(values) // 2],
        "min_values": min(values),
        "max_values": max(values),
        "aggregate_sha256_of_sample_sha256s": agg.hexdigest(),
    }
    stats_path.write_text(json.dumps(stats, indent=1) + "\n", encoding="utf-8")
    print("build_stats " + json.dumps(stats, sort_keys=True))


# --------------------------------------------------------------------------
# Verify (independent re-walk with memoryview offsets)
# --------------------------------------------------------------------------

def _rewalk(mv: memoryview) -> tuple[list[tuple[int, int, int, str]], int, str]:
    n = len(mv)
    if bytes(mv[:4]) == b"GGUF":
        raise SystemExit("verify: GGUF-format source")
    (cnt,) = struct.unpack_from("<i", mv, 0)
    pos = 4
    spans = []
    for _ in range(cnt):
        (ln,) = struct.unpack_from("<i", mv, pos)
        name = bytes(mv[pos + 4:pos + 4 + ln]).decode("ascii")
        pos += 4 + ln
        ncall, nval = struct.unpack_from("<ii", mv, pos)
        pos += 8
        spans.append((pos, pos + 4 * nval, ncall, name))
        pos += 4 * nval
    last_call, dlen = struct.unpack_from("<ii", mv, pos)
    pos += 8
    if pos + dlen != n:
        raise SystemExit(f"verify: walk ends at {pos + dlen}, file has {n} bytes")
    return spans, last_call, bytes(mv[pos:pos + dlen]).decode("utf-8", errors="replace")


def cmd_verify(a) -> None:
    data_root = Path(a.data_root)
    resources = read_resources(Path(a.resources))
    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0].get("role") != "primary":
        raise SystemExit("verify: manifest must declare exactly one primary series " + SERIES_ID)
    ser = series[0]
    index_path = data_root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_id = {r["sample_id"]: r for r in rows}
    if len(rows) != len(resources) or set(by_id) != {r["sample_id"] for r in resources}:
        raise SystemExit("verify: index rows do not match pinned resources one-to-one")
    on_disk = sorted(p.name for p in (data_root / "samples" / DATASET_ID / SERIES_ID).glob("*"))
    if on_disk != sorted(f"{r['sample_id']}.bin" for r in resources):
        raise SystemExit("verify: unexpected or missing files in the sample directory")
    total_bytes = 0
    total_values = 0
    vals = []
    for res in resources:
        row = by_id[res["sample_id"]]
        for key, want in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "float"),
                          ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4),
                          ("float_format", "ieee754")):
            if row.get(key) != want:
                raise SystemExit(f"verify: {res['sample_id']}: index {key}={row.get(key)!r}, want {want!r}")
        src = Path(a.downloads) / "imatrix" / res["imatrix_file"]
        sbuf = src.read_bytes()
        if hashlib.sha256(sbuf).hexdigest() != res["imatrix_sha256"]:
            raise SystemExit(f"verify: source hash mismatch {src}")
        spans, last_call, dataset = _rewalk(memoryview(sbuf))
        sample = (data_root / row["sample_path"]).read_bytes()
        expect_len = sum(e - s for s, e, _, _ in spans)
        if len(sample) != expect_len or len(sample) != row["sample_size_bytes"]:
            raise SystemExit(f"verify: {res['sample_id']}: size {len(sample)} != {expect_len}")
        pos = 0
        for s, e, _, name in spans:
            if sample[pos:pos + (e - s)] != sbuf[s:e]:
                raise SystemExit(f"verify: {res['sample_id']}: entry {name} bytes differ from source")
            pos += e - s
        if hashlib.sha256(sample).hexdigest() != row["sha256"]:
            raise SystemExit(f"verify: {res['sample_id']}: sha256 mismatch")
        f = array.array("f")
        f.frombytes(sample)
        bad = sum(1 for x in f if not (x == x and 0.0 <= x < float("inf")))
        neg_zero = sum(1 for x in f if x == 0.0 and struct.pack("<f", x) != b"\0\0\0\0")
        if bad or neg_zero:
            raise SystemExit(f"verify: {res['sample_id']}: {bad} NaN/Inf/negative and {neg_zero} -0.0 values")
        mn, mx = min(f), max(f)
        if mn != row["min"] or mx != row["max"]:
            raise SystemExit(f"verify: {res['sample_id']}: min/max {mn},{mx} != index {row['min']},{row['max']}")
        distinct = len(set(f))
        if not mx > mn or distinct < 0.05 * len(f) or distinct != row["distinct_values"]:
            raise SystemExit(f"verify: {res['sample_id']}: degenerate sample (distinct={distinct}, n={len(f)})")
        if len(f) != row["value_count"] or row["n_entries"] != len(spans) or row["last_call"] != last_call \
                or row["calibration_dataset_name"] != dataset:
            raise SystemExit(f"verify: {res['sample_id']}: index metadata mismatch")
        if row["license"] not in ("apache-2.0", "mit") or row["base_model_license"] != row["license"]:
            raise SystemExit(f"verify: {res['sample_id']}: license fields not apache-2.0/mit consistent")
        total_bytes += len(sample)
        total_values += len(f)
        vals.append(len(f))
        print(f"ok {res['sample_id']} values={len(f)} distinct={distinct} min={mn:.4g} max={mx:.4g}")
    median = sorted(vals)[len(vals) // 2]
    if len(rows) != ser["sample_count"] or total_bytes != ser["total_size_bytes"]:
        raise SystemExit(f"verify: realized {len(rows)} samples / {total_bytes} B; manifest says "
                         f"{ser['sample_count']} / {ser['total_size_bytes']}")
    if total_values < 10_000 or median < 1_000 or total_bytes > 1_000_000_000:
        raise SystemExit("verify: acceptance floor/cap violated")
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} median_values={median}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    v = sub.add_parser("validate")
    v.add_argument("file")
    v.add_argument("--expect-bytes", type=int)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--resources", required=True)
        b.add_argument("--downloads", required=True)
        b.add_argument("--data-root", required=True)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    a = ap.parse_args()
    if a.cmd == "selftest":
        selftest()
    elif a.cmd == "validate":
        try:
            r = validate_file(Path(a.file))
        except ImatrixError as exc:
            raise SystemExit(f"INVALID {a.file}: {exc}")
        if a.expect_bytes is not None and r["bytes"] != a.expect_bytes:
            raise SystemExit(f"INVALID {a.file}: {r['bytes']} bytes, expected {a.expect_bytes}")
        p, s = r["parsed"], r["stats"]
        print(f"valid {Path(a.file).name}: entries={p['n_entries']} values={s['value_count']} "
              f"last_call={p['last_call']} dataset={p['dataset']!r} min={s['min']:.4g} max={s['max']:.4g} "
              f"zeros={s['zero_count']}")
    elif a.cmd == "build":
        cmd_build(a)
    else:
        cmd_verify(a)


if __name__ == "__main__":
    main()
