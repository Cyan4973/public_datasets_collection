#!/usr/bin/env python3
"""gpt-oss-20b MXFP4 E8M0 block-scale tensors: plan, validate, build, verify.

Pure standard library. Network I/O is done by download.sh with curl; this
script only parses what curl fetched.

Subcommands
  plan      parse index.json + the three pinned safetensors headers and print
            one TSV line per *_scales tensor: name shard abs_start abs_end len
  check     semantic check of one downloaded tensor file
  validate  check every downloaded tensor and write downloaded_tensors.tsv
  build     emit samples + index + ingest stats
  verify    independently re-derive and check the output
  selftest  exercise header parsing and stats on a synthetic safetensors file
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
from collections import Counter
from pathlib import Path

DATASET_ID = "hf_gpt_oss_20b_mxfp4_e8m0_block_scales_u8"
REVISION = "6cee5e81ee83917806bbde320786a8fb61efebee"
INDEX_SHA256 = "0e085b977c4c9942f85938828e8c989ed7d5cdabf852e4da6a67c116cd502cd1"
INDEX_TOTAL_SIZE = 13761264768
# shard -> (header_len N, header sha256, full shard size in bytes from the Hub API)
SHARDS = {
    "model-00000-of-00002.safetensors": (22240, "c3f0da47d5067762957fb7c2498baa7116dca369f7ec21cb87d534131f28a339", 4792272488),
    "model-00001-of-00002.safetensors": (22304, "2a5470e03fce466096b781271d6d5a6584080c97aa3bfe3ef5979b2ad504688f", 4798702184),
    "model-00002-of-00002.safetensors": (7568, "9417871457ee6416db1afa51d00a73fe10bb2b1ff2b82accf9920f60e277681f", 4170342232),
}
NUM_LAYERS = 24
NUM_EXPERTS = 32
BLOCKS = 90  # 2880 input features / 32 elements per MXFP4 block
PROJ = {
    # proj -> (series id, output rows per expert)
    "down_proj": ("gpt_oss_20b_down_proj_e8m0_scales_u8", 2880),
    "gate_up_proj": ("gpt_oss_20b_gate_up_proj_e8m0_scales_u8", 5760),
}
NAME_RE = re.compile(r"^model\.layers\.(\d+)\.mlp\.experts\.(down_proj|gate_up_proj)_scales$")
EXPECTED_TENSORS = NUM_LAYERS * len(PROJ)
EXPECTED_TOTAL_BYTES = NUM_LAYERS * NUM_EXPERTS * BLOCKS * sum(r for _, r in PROJ.values())

# Plausibility of UE8M0 codes for trained weight matrices (scale = 2^(code-127)).
# 0 would mean 2^-127 (zero/fill block) and 255 is the E8M0 NaN encoding; neither is
# expected. Probe windows of all 48 tensors spanned 116..135.
CODE_MIN, CODE_MAX = 64, 191
MIN_DISTINCT = 4
MAX_MODAL_SHARE = 0.90


def die(msg: str) -> None:
    print(f"ERROR: {msg}", file=sys.stderr)
    sys.exit(1)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def tensor_file(download_dir: Path, name: str) -> Path:
    return download_dir / "tensors" / f"{name}.u8"


# ---------------------------------------------------------------- headers

def parse_header(raw: bytes, shard_size: int, header_len: int) -> dict:
    """Parse a safetensors JSON header and check the data-section layout."""
    header = json.loads(raw.decode("utf-8"))
    if not isinstance(header, dict):
        raise ValueError("header is not a JSON object")
    sizes = {"U8": 1, "I8": 1, "BF16": 2, "F16": 2, "F32": 4, "I32": 4, "F64": 8, "I64": 8}
    spans = []
    for name, t in header.items():
        if name == "__metadata__":
            continue
        dtype, shape, offs = t["dtype"], t["shape"], t["data_offsets"]
        if dtype not in sizes:
            raise ValueError(f"{name}: unknown dtype {dtype}")
        n = 1
        for s in shape:
            n *= int(s)
        if offs[1] - offs[0] != n * sizes[dtype]:
            raise ValueError(f"{name}: data_offsets length {offs[1]-offs[0]} != {n}*{sizes[dtype]}")
        spans.append((offs[0], offs[1], name))
    spans.sort()
    pos = 0
    for a, b, name in spans:
        if a != pos:
            raise ValueError(f"{name}: non-contiguous data section at {a} (expected {pos})")
        pos = b
    if shard_size and 8 + header_len + pos != shard_size:
        raise ValueError(f"data section ends at {8 + header_len + pos}, shard size {shard_size}")
    return header


def load_plan(download_dir: Path) -> list[dict]:
    idx_path = download_dir / "model.safetensors.index.json"
    if sha256_file(idx_path) != INDEX_SHA256:
        die("model.safetensors.index.json hash mismatch")
    idx = json.loads(idx_path.read_text())
    if idx.get("metadata", {}).get("total_size") != INDEX_TOTAL_SIZE:
        die("index total_size mismatch")
    wm = idx["weight_map"]
    headers = {}
    for shard, (n, sha, size) in SHARDS.items():
        lenfile = download_dir / "headers" / f"{shard}.len"
        hfile = download_dir / "headers" / f"{shard}.header.json"
        raw_len = lenfile.read_bytes()
        if len(raw_len) != 8 or struct.unpack("<Q", raw_len)[0] != n:
            die(f"{shard}: header length prefix mismatch")
        raw = hfile.read_bytes()
        if len(raw) != n or hashlib.sha256(raw).hexdigest() != sha:
            die(f"{shard}: header bytes mismatch")
        try:
            headers[shard] = parse_header(raw, size, n)
        except (ValueError, KeyError) as exc:
            die(f"{shard}: {exc}")
    # every tensor named in the index must live in the header of its shard, and vice versa
    for name, shard in wm.items():
        if shard not in headers or name not in headers[shard]:
            die(f"index maps {name} to {shard} but the header lacks it")
    for shard, h in headers.items():
        for name in h:
            if name != "__metadata__" and wm.get(name) != shard:
                die(f"{name} in {shard} header but index maps it to {wm.get(name)}")
    plan = []
    for name in sorted(wm):
        if not name.endswith("_scales"):
            continue
        m = NAME_RE.match(name)
        if not m:
            die(f"unexpected scales tensor {name}")
        layer, proj = int(m.group(1)), m.group(2)
        shard = wm[name]
        t = headers[shard][name]
        rows = PROJ[proj][1]
        if t["dtype"] != "U8" or t["shape"] != [NUM_EXPERTS, rows, BLOCKS]:
            die(f"{name}: dtype/shape {t['dtype']} {t['shape']} != U8 [{NUM_EXPERTS},{rows},{BLOCKS}]")
        blocks_name = name[: -len("_scales")] + "_blocks"
        tb = headers[wm[blocks_name]][blocks_name]
        if tb["dtype"] != "U8" or tb["shape"] != [NUM_EXPERTS, rows, BLOCKS, 16]:
            die(f"{blocks_name}: unexpected companion shape {tb['shape']}")
        n = SHARDS[shard][0]
        o0, o1 = t["data_offsets"]
        plan.append({
            "name": name, "layer": layer, "proj": proj, "series_id": PROJ[proj][0],
            "shard": shard, "shape": t["shape"], "start": 8 + n + o0, "end": 8 + n + o1 - 1,
            "length": o1 - o0,
        })
    if len(plan) != EXPECTED_TENSORS:
        die(f"found {len(plan)} scales tensors, expected {EXPECTED_TENSORS}")
    if sorted((p["layer"], p["proj"]) for p in plan) != sorted((l, p) for l in range(NUM_LAYERS) for p in PROJ):
        die("scales tensors do not cover every layer x projection exactly once")
    if sum(p["length"] for p in plan) != EXPECTED_TOTAL_BYTES:
        die("planned total bytes mismatch")
    plan.sort(key=lambda p: (p["layer"], p["proj"]))
    return plan


# ---------------------------------------------------------------- stats

def tensor_stats(data: bytes, shape: list[int]) -> dict:
    e, r, b = shape
    if len(data) != e * r * b:
        raise ValueError(f"length {len(data)} != prod(shape) {e*r*b}")
    counts = Counter(data)
    total = len(data)
    mode, mode_n = counts.most_common(1)[0]
    h0 = -sum(c / total * math.log2(c / total) for c in counts.values())
    per_expert = r * b
    expert_distinct = []
    for k in range(e):
        expert_distinct.append(len(set(data[k * per_expert:(k + 1) * per_expert])))
    const_rows = 0
    for i in range(e * r):
        row = data[i * b:(i + 1) * b]
        if row.count(row[0]) == b:
            const_rows += 1
    return {
        "min": min(counts), "max": max(counts), "distinct": len(counts),
        "mode": mode, "modal_share": round(mode_n / total, 6),
        "h0_bits": round(h0, 4),
        "expert_distinct_min": min(expert_distinct),
        "constant_expert_slices": sum(1 for d in expert_distinct if d == 1),
        "constant_rows": const_rows,
        "histogram": {str(k): counts[k] for k in sorted(counts)},
    }


def check_stats(name: str, st: dict) -> list[str]:
    errs = []
    if st["min"] < CODE_MIN or st["max"] > CODE_MAX:
        errs.append(f"{name}: code range {st['min']}..{st['max']} outside plausible {CODE_MIN}..{CODE_MAX} (0/255 runs?)")
    if st["distinct"] < MIN_DISTINCT:
        errs.append(f"{name}: only {st['distinct']} distinct codes")
    if st["modal_share"] > MAX_MODAL_SHARE:
        errs.append(f"{name}: modal code {st['mode']} covers {st['modal_share']:.3f} of the tensor")
    if st["constant_expert_slices"]:
        errs.append(f"{name}: {st['constant_expert_slices']} constant expert slices")
    return errs


# ---------------------------------------------------------------- commands

def cmd_plan(a) -> None:
    for p in load_plan(Path(a.download_dir)):
        print(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}")


def cmd_check(a) -> None:
    d = Path(a.download_dir)
    plan = {p["name"]: p for p in load_plan(d)}
    p = plan[a.name]
    data = Path(a.file).read_bytes()
    try:
        st = tensor_stats(data, p["shape"])
    except ValueError as exc:
        die(f"{a.name}: {exc}")
    errs = check_stats(a.name, st)
    if errs:
        die("; ".join(errs))
    print(f"ok {a.name} len={len(data)} codes={st['min']}..{st['max']} distinct={st['distinct']} "
          f"mode={st['mode']}({st['modal_share']:.3f}) H0={st['h0_bits']}")


def cmd_validate(a) -> None:
    d = Path(a.download_dir)
    plan = load_plan(d)
    lines = ["name\tshard\tabs_start\tabs_end\tbytes\tsha256"]
    total = 0
    for p in plan:
        f = tensor_file(d, p["name"])
        if not f.is_file() or f.stat().st_size != p["length"]:
            die(f"missing or truncated {f}")
        data = f.read_bytes()
        errs = check_stats(p["name"], tensor_stats(data, p["shape"]))
        if errs:
            die("; ".join(errs))
        lines.append(f"{p['name']}\t{p['shard']}\t{p['start']}\t{p['end']}\t{p['length']}\t{hashlib.sha256(data).hexdigest()}")
        total += p["length"]
    extra = sorted(set(x.name for x in (d / "tensors").iterdir()) - {f"{p['name']}.u8" for p in plan})
    if extra:
        die(f"unexpected files in tensors/: {extra[:5]}")
    (d / "downloaded_tensors.tsv").write_text("\n".join(lines) + "\n")
    print(f"validated {len(plan)} scales tensors, {total} bytes")


def sample_rel(series_id: str, layer: int) -> str:
    return f"samples/{DATASET_ID}/{series_id}/layer_{layer:02d}.bin"


def cmd_build(a) -> None:
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    plan = load_plan(d)
    recorded = {}
    tsv = d / "downloaded_tensors.tsv"
    if not tsv.is_file():
        die("downloaded_tensors.tsv missing; run download.sh")
    for line in tsv.read_text().splitlines()[1:]:
        f = line.split("\t")
        recorded[f[0]] = f[5]
    samples_root = data_root / "samples" / DATASET_ID
    for sid, _ in PROJ.values():
        sd = samples_root / sid
        sd.mkdir(parents=True, exist_ok=True)
        for old in sd.glob("*.bin"):
            old.unlink()
    rows, stats = [], {"dataset_id": DATASET_ID, "revision": REVISION, "tensors": [], "dropped": []}
    for p in plan:
        data = tensor_file(d, p["name"]).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        if recorded.get(p["name"]) != sha:
            die(f"{p['name']}: bytes differ from downloaded_tensors.tsv")
        st = tensor_stats(data, p["shape"])
        errs = check_stats(p["name"], st)
        if errs:
            die("; ".join(errs))
        rel = sample_rel(p["series_id"], p["layer"])
        out = data_root / rel
        tmp = out.with_suffix(".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, out)
        rows.append({
            "dataset_id": DATASET_ID, "series_id": p["series_id"], "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 8, "endianness": "little",
            "element_size_bytes": 1, "sample_size_bytes": len(data), "value_count": len(data),
            "shape": p["shape"], "axes": ["expert", "output_row", "input_block_of_32"],
            "layer": p["layer"], "source_field": p["name"], "source_file": p["shard"],
            "source_byte_range": [p["start"], p["end"]], "revision": REVISION,
            "sha256": sha, "minimum": st["min"], "maximum": st["max"],
            "distinct_codes": st["distinct"], "modal_code": st["mode"], "modal_share": st["modal_share"],
        })
        stats["tensors"].append({"name": p["name"], "series_id": p["series_id"], **st})
        print(f"wrote {rel} codes={st['min']}..{st['max']} distinct={st['distinct']} "
              f"mode={st['mode']}({st['modal_share']:.3f}) H0={st['h0_bits']}")
    idx = data_root / "index" / DATASET_ID / "samples.jsonl"
    idx.parent.mkdir(parents=True, exist_ok=True)
    idx.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows))
    for sid, _ in PROJ.values():
        sel = [r for r in rows if r["series_id"] == sid]
        hist = Counter()
        for t in stats["tensors"]:
            if t["series_id"] == sid:
                hist.update({int(k): v for k, v in t["histogram"].items()})
        tot = sum(hist.values())
        stats[sid] = {
            "samples": len(sel), "bytes": sum(r["sample_size_bytes"] for r in sel),
            "min": min(hist), "max": max(hist), "distinct": len(hist),
            "modal_code": hist.most_common(1)[0][0],
            "modal_share": round(hist.most_common(1)[0][1] / tot, 6),
            "h0_bits": round(-sum(c / tot * math.log2(c / tot) for c in hist.values()), 4),
            "per_tensor_modal_share_range": [min(r["modal_share"] for r in sel), max(r["modal_share"] for r in sel)],
        }
    stats["total_samples"] = len(rows)
    stats["total_bytes"] = sum(r["sample_size_bytes"] for r in rows)
    sp = Path(a.stats)
    sp.parent.mkdir(parents=True, exist_ok=True)
    sp.write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    print(f"built {len(rows)} samples, {stats['total_bytes']} bytes")
    for sid, _ in PROJ.values():
        s = stats[sid]
        print(f"{sid}: {s['samples']} samples {s['bytes']} B codes {s['min']}..{s['max']} distinct {s['distinct']} "
              f"mode {s['modal_code']} share {s['modal_share']} H0 {s['h0_bits']} per-tensor share {s['per_tensor_modal_share_range']}")


def cmd_verify(a) -> None:
    import tomllib
    d = Path(a.download_dir)
    data_root = Path(a.data_root)
    # independent re-derivation: re-read headers and re-slice by offsets from the index
    idx = json.loads((d / "model.safetensors.index.json").read_text())["weight_map"]
    hdrs = {}
    for shard, (n, sha, size) in SHARDS.items():
        raw = (d / "headers" / f"{shard}.header.json").read_bytes()
        if hashlib.sha256(raw).hexdigest() != sha:
            die(f"{shard}: header hash mismatch")
        hdrs[shard] = json.loads(raw)
    expected = {}
    for name, shard in idx.items():
        m = NAME_RE.match(name)
        if not m:
            continue
        layer, proj = int(m.group(1)), m.group(2)
        t = hdrs[shard][name]
        expected[sample_rel(PROJ[proj][0], layer)] = (name, PROJ[proj][0], t["shape"], t["data_offsets"][1] - t["data_offsets"][0])
    if len(expected) != EXPECTED_TENSORS:
        die(f"expected {EXPECTED_TENSORS} tensors, derived {len(expected)}")
    rows = [json.loads(l) for l in (data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if l.strip()]
    if len(rows) != EXPECTED_TENSORS or len({r["sample_path"] for r in rows}) != len(rows):
        die("index row count / uniqueness mismatch")
    on_disk = sorted(str(p.relative_to(data_root)) for p in (data_root / "samples" / DATASET_ID).rglob("*") if p.is_file())
    if on_disk != sorted(expected):
        die("sample files on disk do not match the derived tensor set")
    hashes = set()
    per_series = {sid: [0, 0] for sid, _ in PROJ.values()}
    for r in rows:
        rel = r["sample_path"]
        if rel not in expected:
            die(f"unexpected sample {rel}")
        name, sid, shape, length = expected[rel]
        if r["series_id"] != sid or r["source_field"] != name or r["shape"] != shape:
            die(f"{rel}: index metadata mismatch")
        for k, v in (("dataset_id", DATASET_ID), ("numeric_kind", "uint"), ("bit_width", 8),
                     ("endianness", "little"), ("element_size_bytes", 1)):
            if r[k] != v:
                die(f"{rel}: {k}={r[k]!r}")
        out = (data_root / rel).read_bytes()
        src = tensor_file(d, name).read_bytes()
        if out != src or len(out) != length or r["sample_size_bytes"] != length or r["value_count"] != length:
            die(f"{rel}: sample bytes/length differ from source tensor")
        sha = hashlib.sha256(out).hexdigest()
        if sha != r["sha256"] or sha in hashes:
            die(f"{rel}: hash mismatch or duplicate")
        hashes.add(sha)
        # re-derive stats with a different code path (bytes histogram via bytes.count)
        hist = {c: out.count(bytes([c])) for c in range(256)}
        hist = {c: n for c, n in hist.items() if n}
        lo, hi = min(hist), max(hist)
        mode = max(hist, key=lambda c: (hist[c], -c))
        share = hist[mode] / len(out)
        if (lo, hi, len(hist)) != (r["minimum"], r["maximum"], r["distinct_codes"]):
            die(f"{rel}: min/max/distinct mismatch")
        if abs(share - r["modal_share"]) > 1e-5:
            die(f"{rel}: modal share mismatch")
        if lo < CODE_MIN or hi > CODE_MAX or 0 in hist or 255 in hist:
            die(f"{rel}: implausible E8M0 codes {lo}..{hi}")
        if len(hist) < MIN_DISTINCT or share > MAX_MODAL_SHARE:
            die(f"{rel}: degenerate ({len(hist)} codes, modal share {share:.3f})")
        e, rr, b = shape
        step = rr * b
        for k in range(e):
            sl = out[k * step:(k + 1) * step]
            if sl.count(sl[:1]) == step:
                die(f"{rel}: expert {k} slice constant")
        per_series[sid][0] += 1
        per_series[sid][1] += length
    man = tomllib.loads(Path(a.manifest).read_text())
    mseries = {s["id"]: s for s in man["series"]}
    for sid, (cnt, byt) in per_series.items():
        s = mseries.get(sid)
        if s is None:
            die(f"manifest lacks series {sid}")
        if s["sample_count"] != cnt or s["total_size_bytes"] != byt:
            die(f"{sid}: manifest sample_count/total_size_bytes {s['sample_count']}/{s['total_size_bytes']} != {cnt}/{byt}")
        if cnt != NUM_LAYERS:
            die(f"{sid}: {cnt} samples, expected {NUM_LAYERS}")
    if set(mseries) != set(per_series):
        die("manifest series set mismatch")
    print(f"verify ok: {len(rows)} samples, {sum(v[1] for v in per_series.values())} bytes; " +
          ", ".join(f"{k}={v[0]}/{v[1]}" for k, v in per_series.items()))


def cmd_selftest(a) -> None:
    """Synthetic safetensors: header parse, contiguity check, byte-range slicing, stats."""
    import random
    rng = random.Random(7)
    tensors = {
        "a.weight": ("BF16", [3, 4], bytes(rng.randrange(256) for _ in range(24))),
        "x.down_proj_scales": ("U8", [2, 3, 5], bytes(rng.choice([119, 120, 120, 121, 125]) for _ in range(30))),
        "x.down_proj_blocks": ("U8", [2, 3, 5, 16], bytes(rng.randrange(256) for _ in range(480))),
    }
    hdr, blob, pos = {"__metadata__": {"format": "pt"}}, b"", 0
    for name, (dt, shape, data) in tensors.items():
        hdr[name] = {"dtype": dt, "shape": shape, "data_offsets": [pos, pos + len(data)]}
        blob += data
        pos += len(data)
    hj = json.dumps(hdr).encode()
    hj += b" " * (-len(hj) % 8)
    fileb = struct.pack("<Q", len(hj)) + hj + blob
    n = struct.unpack("<Q", fileb[:8])[0]
    h = parse_header(fileb[8:8 + n], len(fileb), n)
    for name, (dt, shape, data) in tensors.items():
        o0, o1 = h[name]["data_offsets"]
        assert fileb[8 + n + o0:8 + n + o1] == data, name
    st = tensor_stats(tensors["x.down_proj_scales"][2], [2, 3, 5])
    assert st["min"] >= 119 and st["max"] <= 125 and not check_stats("x", st), st
    bad = dict(hdr)
    bad["a.weight"] = {"dtype": "BF16", "shape": [3, 4], "data_offsets": [0, 20]}
    try:
        parse_header(json.dumps(bad).encode(), 0, 0)
        raise AssertionError("bad length not caught")
    except ValueError:
        pass
    assert check_stats("z", tensor_stats(bytes([255] * 30), [2, 3, 5]))
    assert check_stats("z", tensor_stats(bytes([120] * 29 + [121]), [2, 3, 5]))
    out = Path(a.out)
    out.write_bytes(fileb)
    print(f"selftest ok; synthetic file {out} ({len(fileb)} bytes), scales at "
          f"{8 + n + h['x.down_proj_scales']['data_offsets'][0]}..{8 + n + h['x.down_proj_scales']['data_offsets'][1] - 1}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("plan", "check", "validate", "build", "verify"):
        p = sub.add_parser(c)
        p.add_argument("--download-dir", required=True)
        if c == "check":
            p.add_argument("--name", required=True)
            p.add_argument("--file", required=True)
        if c in ("build", "verify"):
            p.add_argument("--data-root", required=True)
        if c == "build":
            p.add_argument("--stats", required=True)
        if c == "verify":
            p.add_argument("--manifest", required=True)
    p = sub.add_parser("selftest")
    p.add_argument("--out", required=True)
    a = ap.parse_args()
    {"plan": cmd_plan, "check": cmd_check, "validate": cmd_validate, "build": cmd_build,
     "verify": cmd_verify, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    main()
