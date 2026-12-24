#!/usr/bin/env python3
"""Independent verification of the Vosk HCLr nextstate samples.

Does not import the build parser. For each pinned model it re-inflates the
downloaded raw-deflate member, re-parses the OpenFST headers with its own
code, locates the state and arc regions by offset arithmetic, streams through
the inflated bytes (carrying partial records across chunk boundaries),
re-derives the nextstate column, and compares it byte-for-byte with the
emitted sample. It also checks CRC32/size, sum(narcs) == numarcs,
nextstate < numstates, index/manifest consistency, and rejects degenerate
samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import tomllib
import zlib
from array import array
from pathlib import Path

DATASET_ID = "alphacephei_vosk_kaldi_hclr_fst_arc_nextstate_u32"
SERIES_ID = "hclr_arc_nextstate_u32"


def fail(msg: str) -> None:
    raise SystemExit(f"VERIFY FAIL: {msg}")


def parse_headers(head: bytes) -> tuple[dict, int]:
    """Return (inner header fields, offset of the first state record)."""
    off = 0

    def hdr(off: int) -> tuple[dict, int]:
        magic = int.from_bytes(head[off : off + 4], "little", signed=True)
        if magic != 0x7EB2FDD6:
            fail(f"bad magic at {off}")
        off += 4
        strs = []
        for _ in range(2):
            n = int.from_bytes(head[off : off + 4], "little")
            strs.append(head[off + 4 : off + 4 + n].decode("ascii"))
            off += 4 + n
        version, flags = struct.unpack_from("<ii", head, off)
        props, start, ns, na = struct.unpack_from("<Qqqq", head, off + 8)
        return dict(type=strs[0], arc=strs[1], version=version, flags=flags, props=props,
                    start=start, ns=ns, na=na), off + 40

    outer, off = hdr(0)
    if (outer["type"], outer["arc"]) != ("olabel_lookahead", "standard"):
        fail(f"outer header {outer['type']}/{outer['arc']}")
    if outer["flags"] & 3:
        fail("outer symbol tables present")
    if int.from_bytes(head[off : off + 4], "little") != 446681434:
        fail("add-on magic mismatch")
    inner, off = hdr(off + 4)
    if (inner["type"], inner["arc"], inner["version"]) != ("const", "standard", 2):
        fail(f"inner header {inner['type']}/{inner['arc']}/v{inner['version']}")
    if inner["flags"] & 3:
        fail("inner symbol tables present")
    if inner["flags"] & 4:
        off += (-off) % 16
    return inner, off


def rederive(member: Path, crc_want: int, usize_want: int, sample: Path) -> dict:
    d = zlib.decompressobj(-15)
    crc = 0
    total = 0
    pending = bytearray()
    phase = "head"
    inner = None
    states_off = arcs_off = arcs_end = 0
    pos = 0  # absolute offset of pending[0]
    narcs_sum = 0
    pos_mismatch = 0
    expect_pos = 0
    h_sample = hashlib.sha256()
    sf = open(sample, "rb")
    compared = 0
    vmin, vmax = 2**32, -1
    runs_equal = 0
    prev_last = None

    def consume(buf: bytearray) -> None:
        nonlocal phase, inner, states_off, arcs_off, arcs_end, pos
        nonlocal narcs_sum, expect_pos, pos_mismatch, compared, vmin, vmax, runs_equal, prev_last
        while True:
            if phase == "head":
                if len(buf) < 4096:
                    return
                inner, states_off = parse_headers(bytes(buf[:4096]))
                arcs_off = states_off + 20 * inner["ns"]
                if inner["flags"] & 4:
                    arcs_off += (-arcs_off) % 16
                arcs_end = arcs_off + 16 * inner["na"]
                del buf[:states_off]
                pos = states_off
                phase = "states"
            elif phase == "states":
                remaining = arcs_off - pos
                state_bytes_left = (states_off + 20 * inner["ns"]) - pos
                if state_bytes_left > 0:
                    k = min(len(buf) // 20, state_bytes_left // 20)
                    if k == 0:
                        return
                    recs = array("I")
                    recs.frombytes(bytes(buf[: 20 * k]))
                    for p, n in zip(recs[1::5], recs[2::5]):
                        if p != expect_pos:
                            pos_mismatch += 1
                        expect_pos += n
                    narcs_sum += sum(recs[2::5])
                    del buf[: 20 * k]
                    pos += 20 * k
                    continue
                if len(buf) < remaining:
                    return
                del buf[:remaining]
                pos = arcs_off
                phase = "arcs"
            elif phase == "arcs":
                left = arcs_end - pos
                k = min(len(buf) // 16, left // 16, 1 << 20)
                if k == 0:
                    if left == 0:
                        phase = "tail"
                        continue
                    return
                mv = memoryview(bytes(buf[: 16 * k])).cast("I")
                nxt = mv[3::4]
                want = nxt.tobytes()
                got = sf.read(len(want))
                if got != want:
                    fail(f"{sample.name}: nextstate mismatch near value {compared}")
                h_sample.update(got)
                compared += k
                lo, hi = min(nxt), max(nxt)
                vmin, vmax = min(vmin, lo), max(vmax, hi)
                arr = array("I", want)
                runs_equal += sum(1 for i in range(1, len(arr)) if arr[i] == arr[i - 1])
                if prev_last is not None and arr[0] == prev_last:
                    runs_equal += 1
                prev_last = arr[-1]
                del buf[: 16 * k]
                pos += 16 * k
            else:  # tail: add-on data, just count
                pos += len(buf)
                buf.clear()
                return

    with open(member, "rb") as f:
        while True:
            raw = f.read(1 << 22)
            piece = d.decompress(raw) if raw else d.flush()
            crc = zlib.crc32(piece, crc)
            total += len(piece)
            pending += piece
            consume(pending)
            if not raw:
                break
    if not d.eof or d.unused_data:
        fail(f"{member.name}: bad deflate termination")
    if crc != crc_want or total != usize_want:
        fail(f"{member.name}: CRC/size mismatch")
    if phase != "tail" or pos <= arcs_end:
        fail(f"{member.name}: stream ended before add-on data (phase={phase})")
    if sf.read(1):
        fail(f"{sample.name}: sample longer than re-derived stream")
    sf.close()
    if narcs_sum != inner["na"] or pos_mismatch:
        fail(f"{member.name}: sum(narcs)={narcs_sum} numarcs={inner['na']} pos_mismatch={pos_mismatch}")
    if compared != inner["na"]:
        fail(f"{member.name}: compared {compared} != numarcs {inner['na']}")
    if vmax >= inner["ns"]:
        fail(f"{member.name}: nextstate {vmax} >= numstates {inner['ns']}")
    return {
        "values": compared,
        "numstates": inner["ns"],
        "min": vmin,
        "max": vmax,
        "equal_neighbour_fraction": runs_equal / max(1, compared - 1),
        "sha256": h_sample.hexdigest(),
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True, type=Path)
    ap.add_argument("--manifest", required=True, type=Path)
    ap.add_argument("--data-root", required=True, type=Path)
    a = ap.parse_args()
    root = a.data_root
    lines = a.sources.read_text(encoding="utf-8").splitlines()
    cols = lines[0].split("\t")
    sources = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l.strip()]
    allowed = {"Apache 2.0", "MIT", "MIT license"}
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text(encoding="utf-8").splitlines() if l.strip()]
    by_model = {r["model"]: r for r in rows}
    if len(rows) != len(sources) or set(by_model) != {s["model"] for s in sources}:
        fail(f"index has {len(rows)} rows for {len(sources)} pinned models")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if on_disk != sorted(f"{s['model']}.u32" for s in sources):
        fail("sample directory contents differ from pinned model list")

    total_bytes = 0
    above_u16_samples = 0
    for s in sources:
        model = s["model"]
        if s["license_cell"] not in allowed:
            fail(f"{model}: non-permissive licence cell {s['license_cell']!r}")
        r = by_model[model]
        for k, v in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                     ("bit_width", 32), ("endianness", "little"), ("element_size_bytes", 4)):
            if r.get(k) != v:
                fail(f"{model}: index field {k}={r.get(k)!r} != {v!r}")
        sample = root / r["sample_path"]
        size = sample.stat().st_size
        if size != r["sample_size_bytes"] or size != 4 * r["value_count"]:
            fail(f"{model}: size mismatch file={size} index={r['sample_size_bytes']} values={r['value_count']}")
        member = root / "downloads" / DATASET_ID / "members" / f"{model}.HCLr.fst.deflate"
        res = rederive(member, int(s["hclr_crc32"]), int(s["hclr_usize"]), sample)
        if (res["numstates"], res["values"]) != (int(s["fst_numstates"]), int(s["fst_numarcs"])):
            fail(f"{model}: re-derived counts differ from pinned sources.tsv values")
        if res["values"] != r["value_count"] or res["sha256"] != r["sha256"]:
            fail(f"{model}: index value_count/sha256 disagree with re-derived stream")
        if res["min"] != r["min"] or res["max"] != r["max"]:
            fail(f"{model}: index min/max disagree with re-derived stream")
        # Degeneracy: big enough, non-constant, targets span (almost) all states,
        # not dominated by repeated neighbours.
        if res["values"] < 1000:
            fail(f"{model}: only {res['values']} values")
        if res["min"] == res["max"]:
            fail(f"{model}: constant sample")
        if res["max"] < 0.9 * (res["numstates"] - 1):
            fail(f"{model}: nextstate max {res['max']} covers <90% of {res['numstates']} states")
        if res["equal_neighbour_fraction"] > 0.5:
            fail(f"{model}: {res['equal_neighbour_fraction']:.2f} equal neighbours (degenerate)")
        if res["max"] > 0xFFFF:
            above_u16_samples += 1
        total_bytes += size
        print(f"ok {model}: values={res['values']} max={res['max']} states={res['numstates']} "
              f"eq_nb={res['equal_neighbour_fraction']:.3f}", flush=True)

    if above_u16_samples < 0.9 * len(sources):
        fail(f"only {above_u16_samples}/{len(sources)} samples use values above 65535")
    man = tomllib.loads(a.manifest.read_text(encoding="utf-8"))
    ser = [x for x in man["series"] if x["id"] == SERIES_ID]
    if len(ser) != 1:
        fail("manifest series missing")
    if ser[0]["sample_count"] != len(rows) or ser[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    if total_bytes > 1_000_000_000:
        fail("primary output exceeds 1 GB cap")
    print(f"verify_ok samples={len(rows)} total_bytes={total_bytes} above_u16_samples={above_u16_samples}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
