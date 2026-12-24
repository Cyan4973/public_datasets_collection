#!/usr/bin/env python3
"""Independent verifier for barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8.

Re-derives every sample from the cached CDFs with its own minimal CDF v3
walker (no code shared with cdf3.py / barrel_uspc.py): CDR -> GDR -> zVDR
chain, VXR tree (VXRnext chain + nested VXRs) to VVR / CVVR leaves, the
per-variable CPR (must be GZIP, type 5), gzip.decompress of every CVVR.
Applies the same record policy (EPOCH fill / Counts fill 255 / Counts above
VALIDMAX 100, first reason in that order) and day policy, then checks byte
equality with the sample files, every index field, non-degeneracy, the
acceptance floors, the 1 GB cap and the manifest totals.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "barrel_uspc_10ms_bremsstrahlung_xray_spectrum_counts_u8"
SERIES_ID = "uspc_xray_counts_u8"
NCH = 30
FILL = 255
VALIDMAX = 100
EPOCH_FILL = -(1 << 63)
MIN_KEPT = 1000
ORDER = ["epoch_fill", "counts_fill", "counts_above_validmax"]


class VerifyError(Exception):
    pass


def be(buf, off, n, signed=True):
    return int.from_bytes(buf[off:off + n], "big", signed=signed)


class Walker:
    def __init__(self, raw: bytes):
        if raw[:8] != bytes.fromhex("cdf30001 0000ffff".replace(" ", "")):
            raise VerifyError("not an uncompressed CDF v3 file")
        self.b = memoryview(raw)
        if be(self.b, 16, 4) != 1:
            raise VerifyError("no CDR at byte 8")
        enc = be(self.b, 36, 4)
        if enc not in (4, 6, 13):
            raise VerifyError(f"data encoding {enc} is not little-endian")
        if not be(self.b, 40, 4) & 1:
            raise VerifyError("CDF is not row-major")
        gdr = be(self.b, 20, 8)
        if be(self.b, gdr + 8, 4) != 2:
            raise VerifyError("GDR missing")
        self.vars = {}
        off = be(self.b, gdr + 20, 8)
        hops = 0
        while off:
            hops += 1
            if hops > 1000 or be(self.b, off + 8, 4) != 8:
                raise VerifyError("bad zVDR chain")
            name = bytes(self.b[off + 84:off + 340]).split(b"\0")[0].decode()
            ndims = be(self.b, off + 340, 4)
            self.vars[name] = {
                "dtype": be(self.b, off + 20, 4),
                "maxrec": be(self.b, off + 24, 4),
                "vxr": be(self.b, off + 28, 8),
                "flags": be(self.b, off + 44, 4),
                "srecords": be(self.b, off + 48, 4),
                "cpr": be(self.b, off + 72, 8),
                "dims": [be(self.b, off + 344 + 4 * i, 4) for i in range(ndims)],
            }
            off = be(self.b, off + 12, 8)

    def leaves(self, off, depth=0):
        if depth > 10:
            raise VerifyError("VXR tree too deep")
        while off:
            if be(self.b, off + 8, 4) != 6:
                raise VerifyError(f"expected VXR at {off}")
            nent = be(self.b, off + 20, 4)
            nused = be(self.b, off + 24, 4)
            base = off + 28
            for i in range(nused):
                first = be(self.b, base + 4 * i, 4)
                last = be(self.b, base + 4 * nent + 4 * i, 4)
                child = be(self.b, base + 8 * nent + 8 * i, 8)
                ctype = be(self.b, child + 8, 4)
                if ctype == 6:
                    yield from self.leaves(child, depth + 1)
                elif ctype in (7, 13):
                    yield first, last, child, ctype
                else:
                    raise VerifyError(f"VXR entry -> record type {ctype}")
            off = be(self.b, off + 12, 8)

    def records(self, name, elem_bytes, per_record):
        v = self.vars[name]
        if v["srecords"] != 0:
            raise VerifyError(f"{name}: sparse records")
        if v["flags"] & 4:
            cpr = v["cpr"]
            if be(self.b, cpr + 8, 4) != 11 or be(self.b, cpr + 12, 4) != 5:
                raise VerifyError(f"{name}: CPR is not GZIP")
        rb = elem_bytes * per_record
        out = []
        nxt = 0
        for first, last, off, ctype in self.leaves(v["vxr"]):
            if first != nxt:
                raise VerifyError(f"{name}: gap/overlap at record {nxt} (block starts {first})")
            want = (last - first + 1) * rb
            size = be(self.b, off, 8)
            if ctype == 13:
                csize = be(self.b, off + 16, 8)
                data = gzip.decompress(bytes(self.b[off + 24:off + 24 + csize]))
            else:
                data = bytes(self.b[off + 12:off + size])[:want]
            if len(data) != want:
                raise VerifyError(f"{name}: block {first}-{last} has {len(data)} bytes, want {want}")
            out.append(data)
            nxt = last + 1
        if nxt != v["maxrec"] + 1:
            raise VerifyError(f"{name}: blocks end at {nxt}, MaxRec+1 = {v['maxrec'] + 1} (pad/virtual records)")
        return b"".join(out)


def rederive(raw: bytes, records: int):
    w = Walker(raw)
    c = w.vars.get("Counts")
    if c is None or c["dtype"] != 11 or c["dims"] != [NCH]:
        raise VerifyError("Counts is not CDF_UINT1 [30]")
    if c["maxrec"] + 1 != records:
        raise VerifyError(f"Counts has {c['maxrec'] + 1} records, pinned {records}")
    counts = w.records("Counts", 1, NCH)
    e = w.vars.get("EPOCH")
    if e is None or e["dtype"] != 33 or e["maxrec"] != c["maxrec"]:
        raise VerifyError("EPOCH is not TT2000 with the Counts record count")
    eraw = w.records("EPOCH", 8, 1)
    epochs = [int.from_bytes(eraw[i:i + 8], "little", signed=True) for i in range(0, len(eraw), 8)]
    reasons = {}
    for r, t in enumerate(epochs):
        if t == EPOCH_FILL:
            reasons[r] = 0
    # scan records containing any byte > VALIDMAX
    for value in range(VALIDMAX + 1, 256):
        token = bytes([value])
        code = 1 if value == FILL else 2
        start = counts.find(token)
        while start != -1:
            r = start // NCH
            reasons[r] = min(reasons.get(r, 9), code)
            start = counts.find(token, start + 1)
    drops = {k: 0 for k in ORDER}
    for code in reasons.values():
        drops[ORDER[code]] += 1
    if reasons:
        kept = b"".join(counts[r * NCH:(r + 1) * NCH] for r in range(records) if r not in reasons)
    else:
        kept = counts
    return kept, drops, epochs


def stats_of(buf: bytes):
    hist = [buf.count(bytes([v])) for v in range(256)]
    present = {v: n for v, n in enumerate(hist) if n}
    n = len(buf)
    return present, n


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--data-root", type=Path, required=True)
    a = ap.parse_args()
    lines = (a.recipe_dir / "sources.tsv").read_text().splitlines()
    head = lines[0].split("\t")
    rows = [dict(zip(head, ln.split("\t"))) for ln in lines[1:] if ln.strip()]
    index = [json.loads(ln) for ln in (a.data_root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines() if ln]
    by_file = {r["source_file"]: r for r in index}
    stats = json.loads((a.data_root / "filtered" / DATASET_ID / "ingest_stats.json").read_text())
    sample_dir = a.data_root / "samples" / DATASET_ID / SERIES_ID
    expected_paths = set()
    total = 0
    sizes = []
    pooled = [0] * 256
    for src in rows:
        fname = src["key"].rsplit("/", 1)[1]
        raw = (a.downloads / "cdf" / fname).read_bytes()
        if len(raw) != int(src["size_bytes"]):
            raise VerifyError(f"{fname}: size mismatch")
        kept, drops, epochs = rederive(raw, int(src["counts_records"]))
        sha_src = hashlib.sha256(raw).hexdigest()
        del raw
        present, n = stats_of(kept)
        day_drop = None
        if n < MIN_KEPT * NCH:
            day_drop = "too_few_records"
        elif len(present) < 3:
            day_drop = "fewer_than_3_distinct_values"
        elif max(present) < 3:
            day_drop = "max_below_3"
        elif max(present.values()) > 0.99 * n:
            day_drop = "one_value_over_99pct"
        per = next(p for p in stats["per_file"] if p["source_file"] == fname)
        if per["records_dropped"] != drops or per["day_drop_reason"] != day_drop:
            raise VerifyError(f"{fname}: drop accounting differs from build ({per['records_dropped']} vs {drops})")
        if day_drop:
            if fname in by_file:
                raise VerifyError(f"{fname}: day should be dropped ({day_drop}) but is indexed")
            print(f"{fname}: dropped day ({day_drop}) confirmed")
            continue
        row = by_file.get(fname)
        if row is None:
            raise VerifyError(f"{fname}: kept day missing from index")
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/bar_{src['payload']}_{src['date']}.u8"
        if row["sample_path"] != rel:
            raise VerifyError(f"{fname}: sample_path {row['sample_path']} != {rel}")
        expected_paths.add(rel)
        sample = (a.data_root / rel).read_bytes()
        if sample != kept:
            raise VerifyError(f"{fname}: sample bytes differ from the independent re-derivation")
        if n % NCH:
            raise VerifyError(f"{fname}: sample is not whole 30-channel records")
        mean = sum(k * v for k, v in present.items()) / n
        want = {
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 8,
            "endianness": "little", "element_size_bytes": 1, "sample_size_bytes": n, "value_count": n,
            "records": n // NCH, "channels_per_record": NCH, "payload": src["payload"], "date": src["date"],
            "records_in_file": int(src["counts_records"]), "records_dropped": drops,
            "min": min(present), "max": max(present), "distinct_values": len(present),
            "zero_fraction": round(present.get(0, 0) / n, 6),
            "top_value_fraction": round(max(present.values()) / n, 6), "mean": round(mean, 6),
            "histogram": {str(k): v for k, v in sorted(present.items())},
            "source_sha256": sha_src, "sample_sha256": hashlib.sha256(sample).hexdigest(),
            "epoch_first_tt2000_ns": epochs[0], "epoch_last_tt2000_ns": epochs[-1],
            "epoch_nonincreasing_steps": sum(1 for x, y in zip(epochs, epochs[1:]) if y <= x),
        }
        for k, v in want.items():
            if row.get(k) != v:
                raise VerifyError(f"{fname}: index field {k} = {row.get(k)!r}, expected {v!r}")
        if present.get(255):
            raise VerifyError(f"{fname}: fill value 255 survived")
        if max(present) > VALIDMAX:
            raise VerifyError(f"{fname}: value above VALIDMAX survived")
        for v, c in present.items():
            pooled[v] += c
        total += n
        sizes.append(n)
        note = "  [>= 80% zeros: reported, not filtered]" if present.get(0, 0) >= 0.8 * n else ""
        print(f"{fname}: OK {n // NCH} records, zeros {present.get(0, 0) / n:.4f}, max {max(present)}, "
              f"mean {mean:.4f}{note}")
    on_disk = {f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in sample_dir.iterdir()}
    if on_disk != expected_paths or len(index) != len(expected_paths):
        raise VerifyError(f"sample files / index rows do not match the kept days: {sorted(on_disk ^ expected_paths)}")
    if total > 1_000_000_000:
        raise VerifyError("primary output exceeds 1 GB")
    sizes.sort()
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    if total < 10_000 or median < 1000:
        raise VerifyError("acceptance floors not met")
    if max(pooled) > 0.8 * total:
        print(f"WARNING: one value holds {max(pooled) / total:.3f} of all primary values")
    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(series) != 1 or series[0]["sample_count"] != len(sizes) or series[0]["total_size_bytes"] != total:
        raise VerifyError(f"manifest totals differ from realized output ({len(sizes)} samples, {total} bytes)")
    print(f"verify OK: {len(sizes)} samples, {total} bytes, median {median} values, "
          f"pooled zero fraction {pooled[0] / total:.4f}, distinct {sum(1 for c in pooled if c)}")


if __name__ == "__main__":
    try:
        main()
    except (VerifyError, OSError, KeyError, ValueError, StopIteration) as exc:
        print(f"VERIFY FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
