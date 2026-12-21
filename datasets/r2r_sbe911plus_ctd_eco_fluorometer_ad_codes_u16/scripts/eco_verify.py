#!/usr/bin/env python3
"""Independent verification of the ECO-AFL fluorometer A/D-code samples.

Re-derives every sample from the local bags with a separate parser (regex
.XMLCON reader, per-scan hex-substring decode instead of bytes.fromhex),
re-applies the same cast policy, and checks: exact sample bytes, the kept
cast set and order, index fields, manifest totals, floors, value range,
degeneracy (fewer than 8 distinct codes / >=80% single value) and duplicate samples.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
import sys
import tarfile
import tomllib
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

DATASET_ID = "r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16"
SERIES_ID = "eco_afl_fluorometer_ad_code_u16"
HEX_LINE = re.compile(r"[0-9A-Fa-f]+")
SENSOR_RE = re.compile(r'<Sensor\s+index="(\d+)"[^>]*>\s*<([A-Za-z0-9_]+)')


def tag_value(text: str, tag: str) -> str | None:
    m = re.search(rf"<{tag}>\s*([^<]*?)\s*</{tag}>", text)
    return m.group(1) if m else None


def layout(xml_bytes: bytes) -> tuple[int, int] | str:
    """Return (bytes_per_scan, voltage_channel) or a rejection string."""
    text = xml_bytes.decode("latin-1")
    cut = text.find("</SBE_InstrumentConfiguration>")
    if cut < 0:
        return "no_closing_tag"
    text = text[:cut]
    inst = text[text.find("<Instrument"):]
    if tag_value(inst, "Name") != "SBE 911plus/917plus CTD":
        return "instrument"
    f = {t: tag_value(inst, t) for t in (
        "FrequencyChannelsSuppressed", "VoltageWordsSuppressed", "ScansToAverage",
        "SurfaceParVoltageAdded", "NmeaPositionDataAdded", "NmeaDepthDataAdded",
        "NmeaTimeAdded", "ScanTimeAdded")}
    if any(v is None or not v.isdigit() for v in f.values()):
        return "flag_missing"
    if f["FrequencyChannelsSuppressed"] != "0" or f["VoltageWordsSuppressed"] != "0" or f["ScansToAverage"] != "1":
        return "unsupported_layout"
    appended = {"SurfaceParVoltageAdded": 3, "NmeaPositionDataAdded": 7, "NmeaDepthDataAdded": 3,
                "NmeaTimeAdded": 4, "ScanTimeAdded": 4}
    bps = 5 * 3 + 4 * 3 + 3
    for k, nbytes in appended.items():
        if f[k] not in ("0", "1"):
            return "bad_append_flag"
        bps += nbytes * int(f[k])
    eco = sorted(int(i) - 5 for i, tag in SENSOR_RE.findall(inst)
                 if tag == "FluoroWetlabECO_AFL_FL_Sensor" and 5 <= int(i) <= 12)
    if not eco:
        return "no_eco"
    return bps, eco[0]


def derive_bag(args: tuple[str, dict[str, str]]) -> list[tuple[str, bytes | None]]:
    bag_dir, src = args
    cruise, fileset = src["cruise_id"], src["fileset_id"]
    path = Path(bag_dir) / f"{cruise}_{fileset}_ctd.tar.gz"
    xmls: dict[str, set[bytes]] = {}
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if ti.isfile() and ti.name.lower().endswith(".xmlcon"):
                key = Path(ti.name).stem.lower()
                xmls.setdefault(key, set()).add(tf.extractfile(ti).read())
    out: list[tuple[str, bytes | None]] = []
    with tarfile.open(path, mode="r|gz") as tf:
        for ti in tf:
            if not (ti.isfile() and ti.name.lower().endswith(".hex")):
                continue
            member = ti.name.split("/", 2)[2]
            key = Path(ti.name).stem.lower()
            if "test" in key or len(xmls.get(key, ())) != 1:
                out.append((member, None))
                continue
            try:
                lay = layout(next(iter(xmls[key])))
            except Exception:
                lay = "error"
            if isinstance(lay, str):
                out.append((member, None))
                continue
            bps, vch = lay
            text = tf.extractfile(ti).read().decode("latin-1")
            rows = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
            if not rows[0].startswith("* Sea-Bird SBE 9 Data File:"):
                out.append((member, None))
                continue
            try:
                end = next(i for i, r in enumerate(rows) if r.rstrip() == "*END*")
            except StopIteration:
                out.append((member, None))
                continue
            hb = [int(m.group(1)) for r in rows[:end]
                  for m in [re.match(r"\* Number of Bytes Per Scan = (\d+)\s*$", r)] if m]
            if hb[-1:] != [bps]:
                out.append((member, None))
                continue
            start = 2 * (15 + 3 * (vch // 2)) + (0 if vch % 2 == 0 else 3)
            codes = []
            n_data = n_bad = 0
            for r in rows[end + 1:]:
                r = r.strip()
                if not r:
                    continue
                n_data += 1
                if len(r) != 2 * bps or not HEX_LINE.fullmatch(r):
                    n_bad += 1
                    continue
                codes.append(int(r[start:start + 3], 16))
            ok = (n_data > 0 and n_bad * 100 <= n_data and len(codes) >= 1000
                  and Counter(codes).most_common(1)[0][1] * 5 < len(codes) * 4
                  and len(set(codes)) >= 8)
            out.append((member, b"".join(c.to_bytes(2, "little") for c in codes) if ok else None))
    return out


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-root", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    root = a.data_root
    lines = (a.recipe_dir / "sources.tsv").read_text().splitlines()
    cols = lines[0].split("\t")
    srcs = [dict(zip(cols, l.split("\t"))) for l in lines[1:] if l.strip()]
    bag_dir = root / "downloads" / DATASET_ID / "bags"
    with ProcessPoolExecutor(max_workers=a.jobs) as ex:
        derived = list(ex.map(derive_bag, [(str(bag_dir), s) for s in srcs]))

    expected = []  # (cruise, fileset, member, payload)
    first_seen = set()  # later byte-identical copies of a kept cast are dropped
    for src, casts in zip(srcs, derived):
        for member, payload in casts:
            if payload is not None and payload not in first_seen:
                first_seen.add(payload)
                expected.append((src["cruise_id"], src["fileset_id"], member, payload))

    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in index_path.read_text().splitlines() if l.strip()]
    if len(rows) != len(expected):
        fail(f"index has {len(rows)} rows, independent derivation keeps {len(expected)} casts")
    sample_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in sample_dir.iterdir())
    if sorted(Path(r["sample_path"]).name for r in rows) != on_disk:
        fail("sample directory contents differ from index")
    hashes = set()
    sizes = []
    for r, (cruise, fileset, member, payload) in zip(rows, expected):
        if (r["cruise_id"], r["fileset_id"], r["source_member"]) != (cruise, fileset, member):
            fail(f"order/identity mismatch at {r['sample_path']} vs {cruise}/{member}")
        want = {"dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2}
        for k, v in want.items():
            if r.get(k) != v:
                fail(f"{r['sample_path']}: {k}={r.get(k)!r}")
        if not r["sample_path"].startswith(f"samples/{DATASET_ID}/{SERIES_ID}/"):
            fail(f"bad sample_path {r['sample_path']}")
        data = (root / r["sample_path"]).read_bytes()
        if data != payload:
            fail(f"{r['sample_path']}: bytes differ from independent re-derivation")
        n = len(data) // 2
        if r["sample_size_bytes"] != len(data) or r["value_count"] != n:
            fail(f"{r['sample_path']}: size/value_count mismatch")
        vals = [int.from_bytes(data[i:i + 2], "little") for i in range(0, len(data), 2)]
        if max(vals) > 4095 or r["min"] != min(vals) or r["max"] != max(vals):
            fail(f"{r['sample_path']}: range/min/max mismatch")
        if len(set(vals)) < 8 or Counter(vals).most_common(1)[0][1] >= 0.8 * n:
            fail(f"{r['sample_path']}: degenerate")
        h = hashlib.sha256(data).hexdigest()
        if h != r["sha256"] or h in hashes:
            fail(f"{r['sample_path']}: sha256 mismatch or duplicate sample")
        hashes.add(h)
        sizes.append(n)

    total_values = sum(sizes)
    total_bytes = 2 * total_values
    if total_values < 10_000 or statistics.median(sizes) < 1000:
        fail("below floor")
    if total_bytes > 1_000_000_000:
        fail("primary output above 1 GB")
    manifest = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    if len(series) != 1:
        fail("manifest series missing")
    if series[0]["sample_count"] != len(rows) or series[0]["total_size_bytes"] != total_bytes:
        fail(f"manifest totals {series[0]['sample_count']}/{series[0]['total_size_bytes']} "
             f"!= realized {len(rows)}/{total_bytes}")
    vessels = sorted({r["vessel"] for r in rows})
    cruises = sorted({r["cruise_id"] for r in rows})
    print(f"verify ok samples={len(rows)} values={total_values} bytes={total_bytes} "
          f"median_values={statistics.median(sizes)} cruises={len(cruises)} vessels={len(vessels)}")


if __name__ == "__main__":
    main()
