#!/usr/bin/env python3
"""Independent verifier for the Plex GPOS PairPos XAdvance recipe.

Does not import scripts/gpos_kern.py. Re-reads the pinned release zips,
re-decodes every static CFF .otf with a second, separately written GPOS walker
(generic ValueRecord field decoding by name), and checks the samples, the
index, the ingest stats and the manifest totals byte for byte.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tomllib
import zipfile
from pathlib import Path

FIELDS = ["XPlacement", "YPlacement", "XAdvance", "YAdvance",
          "XPlaDevice", "YPlaDevice", "XAdvDevice", "YAdvDevice"]
SIGNED = {"XPlacement", "YPlacement", "XAdvance", "YAdvance"}


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    raise SystemExit(1)


class Reader:
    def __init__(self, buf: bytes):
        self.b = buf

    def U16(self, at: int) -> int:
        if not 0 <= at <= len(self.b) - 2:
            raise ValueError(f"read past end at {at}")
        return int.from_bytes(self.b[at:at + 2], "big")

    def S16(self, at: int) -> int:
        if not 0 <= at <= len(self.b) - 2:
            raise ValueError(f"read past end at {at}")
        return int.from_bytes(self.b[at:at + 2], "big", signed=True)

    def U32(self, at: int) -> int:
        if not 0 <= at <= len(self.b) - 4:
            raise ValueError(f"read past end at {at}")
        return int.from_bytes(self.b[at:at + 4], "big")


def value_record(r: Reader, at: int, fmt: int) -> tuple[dict, int]:
    rec = {}
    pos = at
    for bit, name in enumerate(FIELDS):
        if fmt >> bit & 1:
            rec[name] = r.S16(pos) if name in SIGNED else r.U16(pos)
            pos += 2
    return rec, pos - at


def decode_font(font: bytes) -> list[int]:
    f = Reader(font)
    if font[0:4] != b"OTTO":
        raise ValueError("sfnt flavour is not OTTO")
    dirs = {}
    for k in range(f.U16(4)):
        e = 12 + k * 16
        dirs[font[e:e + 4]] = (f.U32(e + 8), f.U32(e + 12))
    for need in (b"head", b"CFF ", b"GPOS"):
        if need not in dirs:
            raise ValueError(f"missing {need!r}")
    head_off = dirs[b"head"][0]
    if f.U16(head_off + 18) != 1000:
        raise ValueError("unitsPerEm != 1000")
    g0, glen = dirs[b"GPOS"]
    g = Reader(font[g0:g0 + glen])
    if g.U16(0) != 1:
        raise ValueError("GPOS major version != 1")
    lookup_list = g.U16(8)
    values: list[int] = []
    for li in range(g.U16(lookup_list)):
        lk = lookup_list + g.U16(lookup_list + 2 + 2 * li)
        kind = g.U16(lk)
        subs = []
        for si in range(g.U16(lk + 4)):
            sub = lk + g.U16(lk + 6 + 2 * si)
            if kind == 9:
                subs.append((g.U16(sub + 2), sub + g.U32(sub + 4)))
            else:
                subs.append((kind, sub))
        if not any(t == 2 for t, _ in subs):
            continue
        if any(t != 2 for t, _ in subs):
            raise ValueError("mixed extension lookup")
        for _, sub in subs:
            fmt = g.U16(sub)
            vf1, vf2 = g.U16(sub + 4), g.U16(sub + 6)
            if (vf1, vf2) != (4, 0):
                raise ValueError(f"unexpected value formats {vf1:#x}/{vf2:#x}")
            if fmt == 1:
                for k in range(g.U16(sub + 8)):
                    pset = sub + g.U16(sub + 10 + 2 * k)
                    pos = pset + 2
                    for _ in range(g.U16(pset)):
                        pos += 2  # secondGlyph
                        rec1, n1 = value_record(g, pos, vf1)
                        _, n2 = value_record(g, pos + n1, vf2)
                        values.append(rec1["XAdvance"])
                        pos += n1 + n2
            elif fmt == 2:
                rows, cols = g.U16(sub + 12), g.U16(sub + 14)
                pos = sub + 16
                for _ in range(rows):
                    for _ in range(cols):
                        rec1, n1 = value_record(g, pos, vf1)
                        _, n2 = value_record(g, pos + n1, vf2)
                        values.append(rec1["XAdvance"])
                        pos += n1 + n2
            else:
                raise ValueError(f"PairPos format {fmt}")
    if not values:
        raise ValueError("no PairPos values")
    return values


def to_le(values: list[int]) -> bytes:
    return b"".join(v.to_bytes(2, "little", signed=True) for v in values)


def main() -> None:
    ap = argparse.ArgumentParser()
    for k in ("recipe-dir", "data-root", "downloads", "samples-dir", "index", "stats", "dataset-id", "series-id"):
        ap.add_argument("--" + k, required=True)
    a = ap.parse_args()
    recipe = Path(a.recipe_dir)
    data_root = Path(a.data_root)
    manifest = tomllib.loads((recipe / "manifest.toml").read_text())
    if manifest["dataset_id"] != a.dataset_id:
        fail("manifest dataset_id mismatch")
    # expected outputs re-derived from the zips
    expected: dict[str, dict] = {}
    seen = set()
    for line in (recipe / "scripts" / "resources.tsv").read_text().splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        rid, fname, size, sha, prefix, n_otf = line.split("\t")[:6]
        zp = Path(a.downloads) / fname
        blob = zp.read_bytes()
        if len(blob) != int(size) or hashlib.sha256(blob).hexdigest() != sha:
            fail(f"{fname}: size or sha256 differs from the pin")
        zf = zipfile.ZipFile(zp)
        lic = zf.read(prefix.split("/")[0] + "/LICENSE.txt").decode("utf-8")
        if "SIL Open Font License, Version 1.1" not in lic or "SIL OPEN FONT LICENSE Version 1.1" not in lic:
            fail(f"{fname}: bundled LICENSE.txt is not OFL 1.1")
        members = [m for m in zf.namelist() if m.startswith(prefix) and m.endswith(".otf")
                   and "/" not in m[len(prefix):]]
        if len(members) != int(n_otf):
            fail(f"{fname}: {len(members)} OTF members != {n_otf}")
        for m in members:
            data = zf.read(m)
            h = hashlib.sha256(data).hexdigest()
            if h in seen:
                continue
            seen.add(h)
            try:
                vals = decode_font(data)
            except ValueError as e:
                fail(f"{fname}:{m}: {e}")
            rel = f"samples/{a.dataset_id}/{a.series_id}/{Path(m).stem}.i16le.bin"
            if rel in expected:
                fail(f"duplicate sample name {rel}")
            expected[rel] = {"values": vals, "member": m, "member_sha": h, "resource": rid}
    rows = [json.loads(l) for l in Path(a.index).read_text().splitlines() if l.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        fail("duplicate sample_path rows in index")
    if set(by_path) != set(expected):
        fail(f"index paths differ from re-derived set: missing={sorted(set(expected) - set(by_path))[:3]} "
             f"extra={sorted(set(by_path) - set(expected))[:3]}")
    on_disk = {str(p.relative_to(data_root)) for p in (Path(a.samples_dir) / a.series_id).iterdir()}
    if on_disk != set(expected):
        fail("sample directory contains files not in the re-derived set (or misses some)")
    total_v = total_b = 0
    counts_all: list[int] = []
    for rel, e in sorted(expected.items()):
        r = by_path[rel]
        vals = e["values"]
        raw = to_le(vals)
        disk = (data_root / rel).read_bytes()
        if disk != raw:
            fail(f"{rel}: sample bytes differ from independent decode")
        stored = [int.from_bytes(disk[i:i + 2], "little", signed=True) for i in range(0, len(disk), 2)]
        n = len(stored)
        hist: dict[int, int] = {}
        for v in stored:
            hist[v] = hist.get(v, 0) + 1
        top = max(hist.values())
        checks = {
            "dataset_id": a.dataset_id, "series_id": a.series_id, "numeric_kind": "int",
            "bit_width": 16, "endianness": "little", "element_size_bytes": 2,
            "sample_size_bytes": len(disk), "value_count": n,
            "sample_sha256": hashlib.sha256(disk).hexdigest(),
            "source_member": e["member"], "source_member_sha256": e["member_sha"],
            "source_resource": e["resource"], "min": min(stored), "max": max(stored),
            "distinct_values": len(hist),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                fail(f"{rel}: index field {k}={r.get(k)!r}, expected {v!r}")
        if r.get("format1_values", 0) + r.get("format2_values", 0) != n:
            fail(f"{rel}: format1+format2 counts != value_count")
        if n < 1000:
            fail(f"{rel}: fewer than 1,000 values")
        if len(hist) < 20:
            fail(f"{rel}: degenerate ({len(hist)} distinct values)")
        if top / n >= 0.80:
            fail(f"{rel}: one value fills {top / n:.3f} of the sample")
        if max(stored) == min(stored):
            fail(f"{rel}: constant sample")
        total_v += n
        total_b += len(disk)
        counts_all.append(n)
    series = [s for s in manifest["series"] if s["id"] == a.series_id]
    if len(series) != 1 or len(manifest["series"]) != 1:
        fail("manifest must declare exactly one series with the expected id")
    s = series[0]
    if s["sample_count"] != len(rows) or s["total_size_bytes"] != total_b:
        fail(f"manifest totals sample_count={s['sample_count']} total_size_bytes={s['total_size_bytes']} "
             f"!= realized {len(rows)} / {total_b}")
    stats = json.loads(Path(a.stats).read_text())
    if stats["sample_count"] != len(rows) or stats["total_values"] != total_v or stats["total_size_bytes"] != total_b:
        fail("ingest stats totals mismatch")
    counts_all.sort()
    med = counts_all[len(counts_all) // 2]
    if total_v < 10000 or med < 1000:
        fail("acceptance floor not met")
    print(f"verify ok: samples={len(rows)} values={total_v} bytes={total_b} "
          f"min_sample_values={counts_all[0]} median~{med} unique_fonts={len(seen)}")


if __name__ == "__main__":
    main()
