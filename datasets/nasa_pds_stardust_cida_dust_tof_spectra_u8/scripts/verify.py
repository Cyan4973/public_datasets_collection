#!/usr/bin/env python3
"""Independent verifier for nasa_pds_stardust_cida_dust_tof_spectra_u8.

Re-derives every sample from the local tarballs and index tables with a
separate code path (random-access tar reads, line-wise label parsing,
fixed-width column slicing from the START_BYTE/BYTES of cida_event.fmt
instead of comma splitting), re-applies the channel policy, and
byte-compares the result with the emitted samples, samples.jsonl and the
manifest totals. Pure standard library.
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
from collections import Counter, defaultdict
from pathlib import Path

DATASET_ID = "nasa_pds_stardust_cida_dust_tof_spectra_u8"
N = 8192
H = 4096
TARGET_MEDIAN_MIN = 30  # CIDA-1 split check; calibrated on the NExT archive split below

VOLS = {
    "cida1": dict(tgz="sdcida_0001.tgz", index="cida1_index.tab", root="sdu-c_d-cida-1-edf_hk-v1.0",
                  dsid="SDU-C/D-CIDA-1-EDF/HK-V1.0", tcol=2, dirs=("DATA/EDFASCII/",),
                  targets={"81P/WILD 2 (1978 A2)", "INTERSTELLAR PARTICLES"}, count=76,
                  cols=["HIGH_DIRECT", "HIGH_DELAYED", "LOW_DIRECT", "LOW_DELAYED"], rb=17),
    "next": dict(tgz="sdcida_0002.tgz", index="next_index.tab", root="sdu-c_d-cida-2_3-next-tempel1-v1.0",
                 dsid="SDU-C/D-CIDA-2/3-NEXT-TEMPEL1-V1.0", tcol=8, dirs=("DATA/TEMPEL1/", "DATA/ISP/"),
                 targets={"9P/TEMPEL 1 (1867 G1)", "INTERSTELLAR PARTICLES"}, count=117,
                 cols=["TARGET", "HIGH_STRAIGHT", "HIGH_DELAYED", "LOW_STRAIGHT", "LOW_DELAYED"], rb=92),
}
SERIES_OF = {
    "HIGH_DIRECT": "cida_high_straight_u8", "HIGH_STRAIGHT": "cida_high_straight_u8",
    "HIGH_DELAYED": "cida_high_delayed_u8",
    "LOW_DIRECT": "cida_low_straight_u8", "LOW_STRAIGHT": "cida_low_straight_u8",
    "LOW_DELAYED": "cida_low_delayed_u8", "TARGET": "cida_target_u8",
}
FAILS: list[str] = []


def fail(msg: str) -> None:
    FAILS.append(msg)
    print("FAIL", msg)


def science_specs(path: Path, v: dict) -> dict[str, str]:
    out = {}
    for line in path.read_text("ascii").splitlines():
        if not line.strip():
            continue
        # quoted CSV without embedded commas inside quotes for these fields
        parts = [p.strip().strip('"').strip() for p in line.split(",")]
        spec, target = parts[0], parts[v["tcol"]]
        if spec.upper().startswith(v["dirs"]) and target in v["targets"]:
            out[f"{v['root']}/{spec.lower()}"] = target
    return out


def fmt_columns(text: str) -> list[tuple[str, int, int]]:
    cols = []
    for block in re.findall(r"OBJECT\s*=\s*COLUMN(.*?)END_OBJECT\s*=\s*COLUMN", text, re.S):
        name = re.search(r"\bNAME\s*=\s*(\S+)", block).group(1)
        sb = int(re.search(r"\bSTART_BYTE\s*=\s*(\d+)", block).group(1))
        nb = int(re.search(r"\bBYTES\s*=\s*(\d+)", block).group(1))
        cols.append((name, sb, nb))
    return cols


def label_kv(raw: bytes) -> tuple[dict, int, int]:
    kv = {}
    pos = 0
    text = raw[:20000].decode("ascii", "replace")
    for line in text.split("\r\n"):
        if line.strip() == "END":
            break
        if "=" in line and not line.startswith(" "):
            k, val = line.split("=", 1)
            kv.setdefault(k.strip(), val.strip().strip('"'))
    ev = int(kv["^EVENT_TABLE"].split("<")[0]) - 1
    hd = int(kv["^HEADER_TABLE"].split("<")[0]) - 1
    m = re.search(r"OBJECT\s*=\s*EVENT_TABLE(.*?)END_OBJECT", text, re.S)
    blk = m.group(1)
    for k in ("ROWS", "ROW_BYTES", "COLUMNS"):
        kv["EV_" + k] = int(re.search(r"%s\s*=\s*(\d+)" % k, blk).group(1))
    return kv, ev, hd


notes_med: dict = {}


def channel_policy(vk: str, cols: dict, fdaq_target: str, notes: Counter) -> dict:
    """Return {series: (column, a, b)} for traces to emit (before constancy)."""
    keep = {}
    if vk == "next":
        carriers = []
        for c, vals in cols.items():
            miss = [i for i, x in enumerate(vals) if x == -1]
            if len(miss) == N:
                continue
            if not miss:
                if c == "TARGET":
                    notes["bad_pattern"] += 1
                    continue
                keep[SERIES_OF[c]] = (c, 0, N)
            elif c == "TARGET" and miss == list(range(H, N)):
                keep[SERIES_OF[c]] = (c, 0, H)
            elif c.startswith("LOW_") and miss == list(range(0, H)):
                keep[SERIES_OF[c]] = (c, H, N)
                carriers.append(c)
            else:
                notes["bad_pattern"] += 1
        if "cida_target_u8" in keep:
            notes_med["next_target_min"] = min(notes_med.get("next_target_min", 999), statistics.median(cols["TARGET"][:H]))
            for c in ("LOW_STRAIGHT", "LOW_DELAYED"):
                if c not in carriers and min(cols[c][:H]) >= 0:
                    notes_med["next_low_first_half_max"] = max(notes_med.get("next_low_first_half_max", -1), statistics.median(cols[c][:H]))
            exp = "LOW_DELAYED" if any(x != -1 for x in cols["LOW_DELAYED"]) else "LOW_STRAIGHT"
            notes["rule_agree" if carriers == [exp] else "rule_mismatch"] += 1
        return keep
    if any(-1 in vals for vals in cols.values()):
        raise SystemExit("CIDA-1 trace with -1")
    def active(c):
        return len(set(cols[c])) > 1
    carrier = None
    if fdaq_target == "1":
        carrier = "LOW_DELAYED" if active("LOW_DELAYED") else ("LOW_DIRECT" if active("LOW_DIRECT") else None)
    split_ok = carrier is not None and statistics.median(cols[carrier][:H]) >= TARGET_MEDIAN_MIN
    for c in cols:
        if c == carrier:
            if split_ok:
                keep["cida_target_u8"] = (c, 0, H)
                keep[SERIES_OF[c]] = (c, H, N)
            continue
        keep[SERIES_OF[c]] = (c, 0, N)
    return keep


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", type=Path, required=True)
    ap.add_argument("--recipe-dir", type=Path, required=True)
    a = ap.parse_args()
    root = a.data_dir
    dl = root / "downloads" / DATASET_ID
    expected: dict[str, bytes] = {}
    notes: Counter = Counter()
    for vk, v in VOLS.items():
        specs = science_specs(dl / v["index"], v)
        if len(specs) != v["count"]:
            fail(f"{vk}: {len(specs)} science specs, expected {v['count']}")
        with tarfile.open(dl / v["tgz"], mode="r:gz") as tf:
            infos = {ti.name: ti for ti in tf.getmembers() if ti.isfile()}
            dirs = {m.rsplit("/", 1)[0] for m in specs}
            need = [m for m in specs if m in infos]
            need += [n for d in dirs for n in (d + "/cida_event.fmt", d + "/cida_header.fmt") if n in infos]
            blobs = {}
            # read in archive order: gzip streams only seek forward cheaply
            for n in sorted(need, key=lambda n: infos[n].offset_data):
                blobs[n] = tf.extractfile(infos[n]).read()
        fmt_cache = {}
        for d in dirs:
            if d + "/cida_event.fmt" not in blobs or d + "/cida_header.fmt" not in blobs:
                fail(f"fmt files missing in {d}")
                continue
            fmt_cache[d] = (fmt_columns(blobs[d + "/cida_event.fmt"].decode("ascii")),
                            re.findall(r"^\s*NAME\s*=\s*(\S+)", blobs[d + "/cida_header.fmt"].decode("ascii"), re.M))
        if True:
            for member in sorted(specs):
                if member not in blobs:
                    fail(f"missing member {member}")
                    continue
                raw = blobs.pop(member)
                d = member.rsplit("/", 1)[0]
                if d not in fmt_cache:
                    continue
                ev_cols, hdr_names = fmt_cache[d]
                if [c[0] for c in ev_cols[: len(v["cols"])]] != v["cols"]:
                    fail(f"{d}: event fmt columns {[c[0] for c in ev_cols[:5]]}")
                kv, ev, hd = label_kv(raw)
                if kv.get("DATA_SET_ID") != v["dsid"] or kv.get("TARGET_NAME") != specs[member]:
                    fail(f"{member}: label DATA_SET_ID/TARGET_NAME mismatch")
                if (kv["EV_ROWS"], kv["EV_ROW_BYTES"]) != (N, v["rb"]) or len(raw) - ev != N * v["rb"]:
                    fail(f"{member}: event table geometry")
                    continue
                hdr = dict(zip(hdr_names, (x.strip() for x in raw[hd: raw.index(b"\r\n", hd)].decode().split(","))))
                cols = {}
                for name, sb, nb in ev_cols[: len(v["cols"])]:
                    vals = []
                    for r in range(N):
                        base = ev + r * v["rb"] + sb - 1
                        x = int(raw[base: base + nb])
                        if not -1 <= x <= 255:
                            fail(f"{member}: {name} row {r} value {x}")
                        vals.append(x)
                    cols[name] = vals
                for r in range(N):
                    if raw[ev + r * v["rb"] + v["rb"] - 2: ev + r * v["rb"] + v["rb"]] != b"\r\n":
                        fail(f"{member}: row {r} not CRLF-terminated at ROW_BYTES")
                        break
                keep = channel_policy(vk, cols, hdr.get("FDAQ_TARGET", ""), notes)
                stem = f"{vk}_{member.rsplit('/', 1)[1][:-4]}"
                for series, (c, s0, s1) in keep.items():
                    seg = cols[c][s0:s1]
                    if min(seg) < 0:
                        fail(f"{member}: -1 inside emitted {series}")
                        continue
                    if len(set(seg)) == 1:
                        continue
                    if Counter(seg).most_common(1)[0][1] / len(seg) > 0.95:
                        continue
                    expected[f"samples/{DATASET_ID}/{series}/{stem}.bin"] = bytes(seg)
    # The CIDA-1 split threshold must separate the NExT ground truth: every
    # archive-separated TARGET half above it, every non-carrier low-gain
    # first half below it.
    print(f"NExT split calibration: {notes_med} threshold {TARGET_MEDIAN_MIN}")
    if not (notes_med.get("next_low_first_half_max", -1) < TARGET_MEDIAN_MIN <= notes_med.get("next_target_min", -1)):
        fail(f"target median threshold {TARGET_MEDIAN_MIN} does not separate NExT ground truth {notes_med}")
    if notes["rule_mismatch"]:
        fail(f"NExT carrier rule mismatches: {notes['rule_mismatch']} (agree {notes['rule_agree']})")
    print(f"policy notes: {dict(notes)}")

    # Emitted samples vs expectation.
    idx_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(l) for l in idx_path.read_text().splitlines() if l.strip()]
    on_disk = {str(p.relative_to(root)) for p in (root / "samples" / DATASET_ID).rglob("*.bin")}
    if set(expected) != on_disk:
        fail(f"sample set differs: missing {sorted(set(expected) - on_disk)[:3]} extra {sorted(on_disk - set(expected))[:3]}")
    if {r["sample_path"] for r in rows} != on_disk or len(rows) != len(on_disk):
        fail("samples.jsonl does not list exactly the sample files")
    per_series = defaultdict(lambda: [0, 0])
    req = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
           "element_size_bytes", "sample_size_bytes", "value_count")
    for r in rows:
        if any(k not in r for k in req):
            fail(f"index row lacks fields: {r.get('sample_path')}")
            continue
        p = r["sample_path"]
        data = (root / p).read_bytes()
        if p in expected and data != expected[p]:
            fail(f"byte mismatch {p}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"], r["element_size_bytes"]) != \
                (DATASET_ID, "uint", 8, "little", 1):
            fail(f"bad typing in index row {p}")
        if r["sample_size_bytes"] != len(data) or r["value_count"] != len(data):
            fail(f"size mismatch {p}")
        if r.get("sha256") != hashlib.sha256(data).hexdigest():
            fail(f"sha256 mismatch {p}")
        if r.get("min") != min(data) or r.get("max") != max(data) or len(set(data)) < 2:
            fail(f"min/max/constant problem {p}")
        if not p.startswith(f"samples/{DATASET_ID}/{r['series_id']}/"):
            fail(f"series/path mismatch {p}")
        per_series[r["series_id"]][0] += 1
        per_series[r["series_id"]][1] += len(data)

    man = tomllib.loads((a.recipe_dir / "manifest.toml").read_text())
    man_ids = set()
    for s in man["series"]:
        sid = s["id"]
        man_ids.add(sid)
        got = per_series.get(sid, [0, 0])
        if [s["sample_count"], s["total_size_bytes"]] != got:
            fail(f"manifest {sid}: declared {s['sample_count']}/{s['total_size_bytes']} realized {got[0]}/{got[1]}")
        if (s["numeric_kind"], s["bit_width"], s["endianness"], s["role"]) != ("uint", 8, "little", "primary"):
            fail(f"manifest {sid}: typing/role")
    if set(per_series) - man_ids:
        fail(f"series not in manifest: {set(per_series) - man_ids}")
    sizes = sorted(r["value_count"] for r in rows)
    total = sum(sizes)
    med = statistics.median(sizes) if sizes else 0
    print(f"samples={len(rows)} values={total} median={med} per_series={dict(per_series)}")
    if total < 10000 or med < 1000:
        fail("below repository floor")
    if total > 1_000_000_000:
        fail("above 1 GB cap")
    if FAILS:
        print(f"verify FAILED with {len(FAILS)} problem(s)")
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
