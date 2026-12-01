#!/usr/bin/env python3
"""Independent verifier for bro_cpt_iso22476_cone_resistance_f32.

Re-derives every sample from the local object XMLs with a string-level parser
(no xml.etree, no decimal module, no code shared with bro_cpt.py), then checks
sample bytes, the sample index, manifest counts and non-degeneracy.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import tomllib
from array import array
from pathlib import Path

DATASET_ID = "bro_cpt_iso22476_cone_resistance_f32"
FIELDS = (
    "penetrationLength depth elapsedTime coneResistance correctedConeResistance "
    "netConeResistance magneticFieldStrengthX magneticFieldStrengthY "
    "magneticFieldStrengthZ magneticFieldStrengthTotal electricalConductivity "
    "inclinationEW inclinationNS inclinationX inclinationY inclinationResultant "
    "magneticInclination magneticDeclination localFriction poreRatio temperature "
    "porePressureU1 porePressureU2 porePressureU3 frictionRatio"
).split()
QC, FS = 3, 18
EXPECTED_SOURCES = 3124
QC_FINE = "cpt_cone_resistance_qc_res0001mpa_f32"
QC_COARSE = "cpt_cone_resistance_qc_res001mpa_f32"
FS_SERIES = "cpt_local_friction_fs_res0001mpa_f32"
SERIES = (QC_FINE, QC_COARSE, FS_SERIES)
REQUIRED = {
    "dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width",
    "endianness", "element_size_bytes", "sample_size_bytes", "value_count",
}
TOKEN_RE = re.compile(r"^-?\d+(\.\d+)?$")


def fail(msg: str) -> None:
    print(f"VERIFY FAIL: {msg}", file=sys.stderr)
    sys.exit(1)


def milli(tok: str) -> int | None:
    """Exact integer thousandths of a decimal token, None if finer."""
    neg = tok.startswith("-")
    body = tok[1:] if neg else tok
    whole, _, frac = body.partition(".")
    if len(frac) > 3:
        if frac[3:].strip("0"):
            return None
        frac = frac[:3]
    val = int(whole) * 1000 + int((frac + "000")[:3])
    return -val if neg else val


def classify(tokens: list[str]) -> str:
    ms = []
    for t in tokens:
        m = milli(t)
        if m is None:
            return "finer"
        ms.append(m)
    n = len(ms)
    if 2 * sum(m % 100 == 0 for m in ms) >= n:
        return "0.1"
    if 2 * sum(m % 10 == 0 for m in ms) >= n:
        return "0.01"
    return "0.001"


def between(text: str, start: str, end: str, pos: int = 0) -> tuple[str, int]:
    a = text.find(start, pos)
    if a < 0:
        raise ValueError(f"missing {start}")
    b = text.find(end, a + len(start))
    if b < 0:
        raise ValueError(f"missing {end}")
    return text[a + len(start):b], b


def derive(path: Path, bro_id: str) -> dict[str, list[str]]:
    text = path.read_text(encoding="utf-8")
    if not text.startswith("<?xml") or "<dispatchDataResponse" not in text[:400]:
        raise ValueError("not a dispatchDataResponse XML")
    obj, _ = between(text, "<CPT_O ", "</CPT_O>")
    if f"<brocom:broId>{bro_id}</brocom:broId>" not in obj:
        raise ValueError("broId mismatch")
    if "<brocom:qualityRegime>IMBRO</brocom:qualityRegime>" not in obj:
        raise ValueError("not IMBRO")
    if not re.search(r"<cptStandard[^>]*>ISO22476D1</cptStandard>", obj):
        raise ValueError("not ISO22476D1")
    params, _ = between(obj, "<cptcommon:parameters>", "</cptcommon:parameters>")
    pairs = re.findall(r"<cptcommon:(\w+)>\s*(\w+)\s*</cptcommon:\1>", params)
    if [p for p, _ in pairs] != FIELDS:
        raise ValueError("parameter order differs from the 25-field record")
    flag = {p: v == "ja" for p, v in pairs}
    result, _ = between(obj, "<cptcommon:cptResult>", "</cptcommon:cptResult>")
    m = re.search(r'<swe:TextEncoding ([^>]*)/>', result)
    attrs = dict(re.findall(r'(\w+)="([^"]*)"', m.group(1))) if m else {}
    if (attrs.get("decimalSeparator"), attrs.get("tokenSeparator"), attrs.get("blockSeparator")) != (".", ",", ";"):
        raise ValueError("unexpected TextEncoding")
    values, _ = between(result, "<cptcommon:values>", "</cptcommon:values>")
    records = [blk.split(",") for blk in values.strip().split(";") if blk.strip()]
    if not records or any(len(r) != 25 for r in records):
        raise ValueError("malformed values block")

    def col(i: int) -> list[str]:
        out = []
        for r in records:
            t = r[i].strip()
            if not TOKEN_RE.match(t):
                raise ValueError(f"bad token {t!r}")
            if float(t) == -999999.0:
                continue
            out.append(t)
        return out

    got: dict[str, list[str]] = {"_dupkey": (tuple(col(QC)), tuple(col(FS)))}
    if flag["coneResistance"]:
        qc = col(QC)
        if len(set(qc)) >= 10:
            lat = classify(qc)
            if lat == "0.001":
                got[QC_FINE] = qc
            elif lat == "0.01":
                got[QC_COARSE] = qc
    if flag["localFriction"]:
        fs = col(FS)
        if len(set(fs)) >= 10 and classify(fs) == "0.001":
            got[FS_SERIES] = fs
    return got


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest", required=True)
    ap.add_argument("--data-root", required=True)
    a = ap.parse_args()
    root = Path(a.data_root)
    lines = Path(a.sources).read_text(encoding="utf-8").splitlines()[1:]
    ids = [ln.split("\t")[0] for ln in lines if ln]
    if len(ids) != EXPECTED_SOURCES or len(set(ids)) != len(ids):
        fail(f"sources.tsv has {len(ids)} ids, expected {EXPECTED_SOURCES} unique")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(x) for x in index_path.read_text(encoding="utf-8").splitlines() if x]
    by_key = {}
    for r in rows:
        missing = REQUIRED - r.keys()
        if missing:
            fail(f"index row missing {sorted(missing)}")
        if (r["dataset_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"], r.get("float_format")) != (DATASET_ID, "float", 32, "little", 4, "ieee754"):
            fail(f"bad index metadata {r['sample_path']}")
        key = (r["series_id"], Path(r["sample_path"]).stem)
        if key in by_key:
            fail(f"duplicate index row {key}")
        by_key[key] = r

    obj_dir = root / "downloads" / DATASET_ID / "objects"
    expected = {}
    first_with_key: dict = {}
    dropped_dups = 0
    for n, bro_id in enumerate(ids, 1):
        try:
            got = derive(obj_dir / f"{bro_id}.xml", bro_id)
        except (OSError, ValueError) as exc:
            fail(f"{bro_id}: {exc}")
        dupkey = got.pop("_dupkey")
        if dupkey in first_with_key:
            dropped_dups += 1
            continue
        first_with_key[dupkey] = bro_id
        for sid, toks in got.items():
            expected[(sid, bro_id)] = toks
        if n % 500 == 0:
            print(f"rederived {n}/{len(ids)}", flush=True)
    if set(expected) != set(by_key):
        extra = sorted(set(by_key) - set(expected))[:5]
        lost = sorted(set(expected) - set(by_key))[:5]
        fail(f"index/sample set differs: extra={extra} missing={lost}")

    stats = {sid: {"n": 0, "values": 0, "bytes": 0, "counts": [], "distinct": set()} for sid in SERIES}
    for (sid, bro_id), toks in sorted(expected.items()):
        r = by_key[(sid, bro_id)]
        arr = array("f", (float(t) for t in toks))
        if sys.byteorder != "little":
            arr.byteswap()
        payload = arr.tobytes()
        p = root / r["sample_path"]
        if r["sample_path"] != f"samples/{DATASET_ID}/{sid}/{bro_id}.bin":
            fail(f"unexpected sample path {r['sample_path']}")
        disk = p.read_bytes()
        if disk != payload:
            fail(f"sample bytes differ from re-derivation: {p}")
        if (r["value_count"], r["sample_size_bytes"]) != (len(toks), len(payload)):
            fail(f"index counts wrong for {p}")
        if r.get("sha256") and r["sha256"] != hashlib.sha256(disk).hexdigest():
            fail(f"index sha256 wrong for {p}")
        vals = array("f", disk if sys.byteorder == "little" else payload)
        if any(not math.isfinite(v) for v in vals):
            fail(f"non-finite value in {p}")
        if len(set(vals)) < 10:
            fail(f"degenerate sample {p}")
        if r.get("min") is not None and (r["min"] != min(vals) or r["max"] != max(vals)):
            fail(f"index min/max wrong for {p}")
        st = stats[sid]
        st["n"] += 1
        st["values"] += len(toks)
        st["bytes"] += len(payload)
        st["counts"].append(len(toks))
        st["distinct"].update(vals[:: max(1, len(vals) // 50)])

    for sid in SERIES:
        d = root / "samples" / DATASET_ID / sid
        on_disk = {f.stem for f in d.glob("*.bin")} if d.is_dir() else set()
        if on_disk != {b for s, b in expected if s == sid}:
            fail(f"stray or missing sample files in {d}")

    manifest = tomllib.loads(Path(a.manifest).read_text(encoding="utf-8"))
    mseries = {s["id"]: s for s in manifest["series"]}
    if set(mseries) != set(SERIES):
        fail(f"manifest series {sorted(mseries)} != {sorted(SERIES)}")
    all_counts = []
    total_values = total_bytes = 0
    for sid in SERIES:
        st, ms = stats[sid], mseries[sid]
        if st["n"] == 0 or len(st["distinct"]) < 100:
            fail(f"series {sid} empty or degenerate")
        if (ms["sample_count"], ms["total_size_bytes"]) != (st["n"], st["bytes"]):
            fail(f"manifest {sid}: claims {ms['sample_count']} samples/{ms['total_size_bytes']} B, "
                 f"realized {st['n']}/{st['bytes']}")
        c = sorted(st["counts"])
        print(f"series {sid}: samples={st['n']} values={st['values']} bytes={st['bytes']} "
              f"median_values={c[len(c) // 2]} min={c[0]} max={c[-1]}")
        all_counts += c
        total_values += st["values"]
        total_bytes += st["bytes"]
    all_counts.sort()
    median = all_counts[len(all_counts) // 2]
    if total_values < 10_000 or median < 1000 or total_bytes > 1_000_000_000:
        fail(f"floor/cap check: values={total_values} median={median} bytes={total_bytes}")
    if len({hashlib.sha256((root / r["sample_path"]).read_bytes()).hexdigest() + r["series_id"] for r in rows}) != len(rows):
        fail("byte-identical samples remain within a series")
    print(f"duplicate registrations dropped: {dropped_dups}")
    print(f"VERIFY OK samples={len(all_counts)} values={total_values} bytes={total_bytes} median_values={median}")


if __name__ == "__main__":
    main()
