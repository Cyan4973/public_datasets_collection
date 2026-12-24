#!/usr/bin/env python3
"""Independent verifier for the THEMIS L1 mom ESA-ion pres1 samples.

Re-derives every sample from the cached 64 KiB block runs with its own
minimal CDF walk (it does not use cdfrange.py): CDR -> GDR -> zVDR chain by
name -> VXR (offsets read at 28 + 8*Nentries from the record start) -> VVR.
thX_mom must sit in exactly one VXR with one used entry pointing to one plain
VVR. It re-applies the record policy, byte-compares each sample, recomputes
every index field, re-derives the skipped days, rejects degenerate samples,
checks scope (all three probes, every year 2008-2026), the manifest totals,
and that the control day's whole-file decode equals its range decode.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import json
import struct
import sys
import time as _time
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import themis_mom as T  # noqa: E402  (constants, pinned sources and paths only)

REQUIRED_INDEX = ["dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
                  "endianness", "element_size_bytes", "sample_size_bytes", "value_count"]
MIN_DISTINCT = 1000
MAX_MODE_SHARE = 0.05
YEARS = range(2008, 2027)


class Fail(Exception):
    pass


class Runs:
    """Byte reader over run files <firstblock>_<count>.bin (or a whole file)."""

    def __init__(self, root: Path | None, size: int, block: int = T.BLOCK, whole: bytes | None = None):
        self.size, self.block, self.whole = size, block, whole
        self.runs = []
        if root is not None:
            for p in sorted(root.glob("*.bin")):
                a, c = (int(x) for x in p.stem.split("_"))
                start = a * block
                if p.stat().st_size == min((a + c) * block, size) - start:
                    self.runs.append((start, p.read_bytes()))

    def read(self, off: int, n: int) -> bytes:
        if self.whole is not None:
            if off < 0 or off + n > len(self.whole):
                raise Fail(f"read {off}+{n} outside file")
            return self.whole[off:off + n]
        out = bytearray()
        pos = off
        while pos < off + n:
            for start, data in self.runs:
                if start <= pos < start + len(data):
                    take = min(start + len(data) - pos, off + n - pos)
                    out += data[pos - start:pos - start + take]
                    pos += take
                    break
            else:
                raise Fail(f"byte {pos} not cached")
        return bytes(out)


def rec_header(src: Runs, off: int, want_type: int) -> int:
    size, rtype = struct.unpack(">qi", src.read(off, 12))
    if rtype != want_type:
        raise Fail(f"record at {off} has type {rtype}, expected {want_type}")
    return size


def find_zvdr(src: Runs, name: str) -> dict:
    if src.read(0, 8) != bytes.fromhex("cdf300010000ffff"):
        raise Fail("not an uncompressed CDF v3")
    rec_header(src, 8, 1)
    gdr, _ver, _rel, enc = struct.unpack(">qiii", src.read(20, 20))
    if enc != 1:
        raise Fail(f"encoding {enc} is not NETWORK")
    rec_header(src, gdr, 2)
    (zhead,) = struct.unpack(">q", src.read(gdr + 20, 8))
    off = zhead
    seen = set()
    while off:
        if off in seen:
            raise Fail("zVDR loop")
        seen.add(off)
        rec_header(src, off, 8)
        nxt, dtype, maxrec, vxr = struct.unpack(">qiiq", src.read(off + 12, 24))
        (flags,) = struct.unpack(">i", src.read(off + 44, 4))
        (cpr,) = struct.unpack(">q", src.read(off + 72, 8))
        nm = src.read(off + 84, 256).split(b"\x00", 1)[0].decode("ascii")
        if nm == name:
            (ndims,) = struct.unpack(">i", src.read(off + 340, 4))
            dims = list(struct.unpack(f">{ndims}i", src.read(off + 344, 4 * ndims)))
            return {"dtype": dtype, "maxrec": maxrec, "vxr": vxr, "flags": flags, "cpr": cpr,
                    "dims": dims}
        off = nxt
    raise Fail(f"zVariable {name} not found")


def var_bytes(src: Runs, name: str, rec_bytes: int, single: bool) -> tuple[dict, bytes]:
    v = find_zvdr(src, name)
    if v["flags"] & 4 or v["cpr"] != -1:
        raise Fail(f"{name} is compressed")
    nrec = v["maxrec"] + 1
    entries = []
    off = v["vxr"]
    nvxr = 0
    while off:
        nvxr += 1
        size = rec_header(src, off, 6)
        nxt, nent, nused = struct.unpack(">qii", src.read(off + 12, 16))
        if not 0 < nused <= nent or 28 + 16 * nent > size:
            raise Fail(f"{name}: bad VXR at {off}")
        firsts = struct.unpack(f">{nent}i", src.read(off + 28, 4 * nent))
        lasts = struct.unpack(f">{nent}i", src.read(off + 28 + 4 * nent, 4 * nent))
        offs = struct.unpack(f">{nent}q", src.read(off + 28 + 8 * nent, 8 * nent))
        entries += [(firsts[i], lasts[i], offs[i]) for i in range(nused)]
        off = nxt
    if single and (nvxr != 1 or len(entries) != 1):
        raise Fail(f"{name}: {nvxr} VXR / {len(entries)} entries, expected exactly one VVR")
    out = bytearray()
    expect = 0
    for first, last, leaf in sorted(entries):
        if first != expect:
            raise Fail(f"{name}: coverage gap at record {expect}")
        rs = rec_header(src, leaf, 7)
        n = min(last, nrec - 1) - first + 1
        if rs - 12 < (last - first + 1) * rec_bytes:
            raise Fail(f"{name}: VVR at {leaf} too short")
        out += src.read(leaf + 12, n * rec_bytes)
        expect = last + 1
    if len(out) != nrec * rec_bytes:
        raise Fail(f"{name}: {len(out)} bytes for {nrec} records")
    return v, bytes(out)


def independent_decode(src: Runs, probe: str) -> tuple[list[int], list[int], list[float]]:
    v, mom = var_bytes(src, f"{probe}_mom", 208, single=True)
    if v["dtype"] != 4 or v["dims"] != [4, 13]:
        raise Fail(f"{probe}_mom type {v['dtype']} dims {v['dims']}")
    n = len(mom) // 208
    words = [struct.unpack_from(">i", mom, r * 208 + 16)[0] for r in range(n)]  # [0][4] -> byte 16
    _, qraw = var_bytes(src, f"{probe}_mom_qf", 2, single=False)
    _, traw = var_bytes(src, f"{probe}_mom_time", 8, single=False)
    qf = list(struct.unpack(f">{n}H", qraw))
    tm = list(struct.unpack(f">{n}d", traw))
    return words, qf, tm


def policy(words, qf, tm):
    st = dict.fromkeys(["kept_records", "dropped_esa_invalid_records",
                        "dropped_qf_undefined_bits_records", "dropped_fill_records",
                        "dropped_nonpositive_records"], 0)
    kept, tk = [], []
    for w, q, t in zip(words, qf, tm):
        if q % 2 == 0:
            st["dropped_esa_invalid_records"] += 1
        elif (q >> 2) & 0x3F:
            st["dropped_qf_undefined_bits_records"] += 1
        elif w == -(2 ** 31):
            st["dropped_fill_records"] += 1
        elif w < 1:
            st["dropped_nonpositive_records"] += 1
        else:
            st["kept_records"] += 1
            kept.append(w)
            tk.append(t)
    st["source_records"] = len(words)
    st["time_backsteps"] = sum(1 for i in range(1, len(tk)) if tk[i] < tk[i - 1])
    st["time_first_unix"] = round(tk[0], 3) if tk else None
    st["time_last_unix"] = round(tk[-1], 3) if tk else None
    return kept, st


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    rows = T.load_sources(a.recipe_dir)
    index_path = a.data_root / "index" / T.DATASET_ID / "samples.jsonl"
    index = [json.loads(line) for line in index_path.read_text().splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        raise Fail("duplicate sample_path in index")
    stats = json.loads((a.data_root / "filtered" / T.DATASET_ID / "ingest_stats.json").read_text())
    sample_dir = a.data_root / "samples" / T.DATASET_ID / T.SERIES_ID
    on_disk = {str(p.relative_to(a.data_root)) for p in sample_dir.rglob("*") if p.is_file()}
    if on_disk != set(by_path):
        raise Fail(f"sample files on disk ({len(on_disk)}) != index rows ({len(by_path)})")
    skipped, seen, digests = [], set(), set()
    total_bytes = 0
    probes, years = set(), set()
    whole_digest = {}
    for row in rows:
        src = Runs(T.day_dir(a.downloads, row), row["size"])
        words, qf, tm = independent_decode(src, row["probe"])
        if len(words) != row["mom_records"]:
            raise Fail(f"{row['probe']} {row['date']}: {len(words)} records, pinned {row['mom_records']}")
        kept, st = policy(words, qf, tm)
        t0 = calendar.timegm(_time.strptime(row["date"], "%Y%m%d"))
        for k in ("time_first_unix", "time_last_unix"):
            if st[k] is not None and not t0 - 3600 <= st[k] <= t0 + 90000:
                raise Fail(f"{row['date']}: {k} outside the day")
        whole_digest[T.day_key(row)] = hashlib.sha256(struct.pack(f"<{len(words)}i", *words)).hexdigest()
        if len(kept) < T.MIN_SAMPLE_VALUES:
            skipped.append((row["probe"], row["date"]))
            continue
        rel = T.sample_rel(row)
        if rel not in by_path:
            raise Fail(f"missing index row for {rel}")
        ir = by_path[rel]
        data = (a.data_root / rel).read_bytes()
        expect = struct.pack(f"<{len(kept)}i", *kept)
        if data != expect:
            raise Fail(f"{rel}: bytes differ from the independent re-derivation")
        counts: dict[int, int] = {}
        for x in kept:
            counts[x] = counts.get(x, 0) + 1
        want = {"dataset_id": T.DATASET_ID, "series_id": T.SERIES_ID, "sample_path": rel,
                "numeric_kind": "int", "bit_width": 32, "endianness": "little",
                "element_size_bytes": 4, "sample_size_bytes": len(data), "value_count": len(kept),
                "probe": row["probe"], "date": row["date"], "min": min(kept), "max": max(kept),
                "distinct_values": len(counts),
                "mode_share": round(max(counts.values()) / len(kept), 6),
                "sha256": hashlib.sha256(data).hexdigest(), **st}
        for k in REQUIRED_INDEX:
            if k not in ir:
                raise Fail(f"{rel}: index lacks {k}")
        for k, v in want.items():
            if ir.get(k) != v:
                raise Fail(f"{rel}: index {k} = {ir.get(k)!r}, re-derived {v!r}")
        if len(counts) < MIN_DISTINCT or want["mode_share"] > MAX_MODE_SHARE or min(kept) == max(kept):
            raise Fail(f"{rel}: degenerate (distinct {len(counts)}, mode share {want['mode_share']})")
        if want["sha256"] in digests:
            raise Fail(f"{rel}: duplicate of another sample")
        digests.add(want["sha256"])
        seen.add(rel)
        total_bytes += len(data)
        probes.add(row["probe"])
        years.add(int(row["date"][:4]))
    if seen != set(by_path):
        raise Fail("index lists samples not re-derived")
    if sorted((s["probe"], s["date"]) for s in stats["skipped_days"]) != sorted(skipped):
        raise Fail("skipped days differ from ingest_stats.json")
    if probes != set(T.PROBES):
        raise Fail(f"probes realized {sorted(probes)}")
    missing_years = [y for y in YEARS if y not in years]
    if missing_years:
        raise Fail(f"years without a sample: {missing_years}")
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == T.SERIES_ID]
    if len(series) != 1:
        raise Fail("manifest series missing")
    if series[0]["sample_count"] != len(seen) or series[0]["total_size_bytes"] != total_bytes:
        raise Fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} != "
                   f"realized {len(seen)}/{total_bytes}")
    ctrl = T.control_row(rows)
    whole = T.control_path(a.downloads, ctrl).read_bytes()
    w, _, _ = independent_decode(Runs(None, len(whole), whole=whole), ctrl["probe"])
    if hashlib.sha256(struct.pack(f"<{len(w)}i", *w)).hexdigest() != whole_digest[T.day_key(ctrl)]:
        raise Fail("control day: whole-file decode != range decode")
    print(f"verify ok: samples={len(seen)} bytes={total_bytes} values={total_bytes // 4} "
          f"skipped={len(skipped)} probes={sorted(probes)} years={min(years)}-{max(years)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Fail as exc:
        raise SystemExit(f"VERIFY FAILED: {exc}")
