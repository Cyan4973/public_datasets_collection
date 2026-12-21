#!/usr/bin/env python3
"""Movebank Argos calculated transmitter frequency (argos:calcul-freq) -> per-deployment float64 Hz samples.

Subcommands (pure standard library, no network):
  selftest                       synthetic end-to-end test of the build and verify paths
  check-meta  --data-root R      DSpace item/bundle JSON: CC0 rights, handle, DOI, pinned bitstream identity
  check-csv   --data-root R      header + full stream check of every pinned CSV (semantic payload validation)
  build       --data-root R      emit samples, index and ingest stats
  verify      --data-root R --manifest M
                                 independent re-derivation (Fraction/integer token parser, separate
                                 grouping code) compared byte for byte with the build output

Rules shared by build and verify (see README.md):
  * rows with sensor-type != argos-doppler-shift are dropped and counted (none expected);
  * empty calcul-freq -> missing (dropped, counted);
  * tokens are 401.d{1,10} (MHz) or 4.d{1,12}E8 (Hz, Java Double.toString); anything else is
    'unparsed' (dropped, counted; fatal above 1% of non-empty tokens of a study);
  * value == 401,650,000 Hz (the nominal-frequency placeholder '401.65' / '4.0165E8') -> missing;
  * value outside [401,620,000, 401,680,000] Hz (the README range 401.620-401.680 MHz) -> dropped, counted;
  * deployment = (tag-local-identifier, individual-local-identifier) within one study file;
    rows sorted by (timestamp, event-id); within one timestamp a row whose value equals an
    already kept value of that timestamp is a duplicate (dropped, counted);
  * a deployment is kept only if every kept value lies on the 0.1 Hz lattice, at least 80% of
    them have a non-zero 0.1 Hz digit (expected ~90%; rejects 1 Hz and coarser lattices),
    it has >= 1,000 kept values and >= 10 distinct values.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import shutil
import statistics
import struct
import sys
import tempfile
from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path

DATASET_ID = "movebank_argos_ptt_calculated_transmit_frequency_f64"
SERIES_ID = "argos_calcul_freq_hz_f64"
RECIPE_DIR = Path(__file__).resolve().parents[1]
STUDIES_TSV = RECIPE_DIR / "scripts" / "studies.tsv"

# Valid range from the study READMEs ('It should be between 401.620 and 401.680 MHz'), applied as specified.
# Observation (probes, 2026-12-20): some tags assigned at the upper band edge report 401.6800-401.6815 MHz;
# those values fall outside the range and are dropped and counted (out_of_range), like every other drop.
LO_HZ = 401_620_000
HI_HZ = 401_680_000
PLACEHOLDER_HZ = 401_650_000
MIN_VALUES = 1000
MIN_TENTH_SHARE = 0.80
MIN_DISTINCT = 10
MAX_MALFORMED_SHARE = 0.001
MAX_UNPARSED_SHARE = 0.01
EXPECTED_SENSOR = "argos-doppler-shift"
REQUIRED_COLUMNS = [
    "event-id",
    "timestamp",
    "argos:calcul-freq",
    "sensor-type",
    "tag-local-identifier",
    "individual-local-identifier",
    "individual-taxon-canonical-name",
]
RE_TS = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(\.\d{1,3})?$")
RE_EVENT = re.compile(r"^\d+$")
RE_MHZ = re.compile(r"^401\.(\d{1,10})$")
RE_HZE = re.compile(r"^4\.(\d{1,12})E8$")
CC0_RIGHTS = "CC0 1.0 Universal"
CC0_URI = "http://creativecommons.org/publicdomain/zero/1.0/"


def log(msg: str) -> None:
    print(msg, flush=True)


def die(msg: str) -> None:
    print(f"FATAL: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


# --------------------------------------------------------------------------- pinned studies


def load_studies(path: Path = STUDIES_TSV) -> list[dict]:
    studies = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line or line.startswith("#"):
            continue
        handle, item, bitstream, size, md5, doi, name = line.split("\t")
        studies.append(
            {
                "handle": handle,
                "num": int(handle.rsplit(".", 1)[1]),
                "item_uuid": item,
                "bitstream_uuid": bitstream,
                "size_bytes": int(size),
                "md5": md5,
                "doi": doi,
                "file_name": name,
            }
        )
    if len(studies) != len({s["num"] for s in studies}):
        die("duplicate study handle in studies.tsv")
    return studies


def csv_path(root: Path, study: dict) -> Path:
    return root / "downloads" / DATASET_ID / "csv" / f"move{study['num']}.csv"


def meta_path(root: Path, study: dict, kind: str) -> Path:
    return root / "downloads" / DATASET_ID / "meta" / f"move{study['num']}.{kind}.json"


def slug(text: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", text.strip()).strip("_")
    return s or "none"


def sample_name(study_num: int, tag: str, ind: str) -> str:
    return f"move{study_num}__tag{slug(tag)}__{slug(ind)}.bin"


# --------------------------------------------------------------------------- check-meta


def cmd_check_meta(root: Path) -> None:
    studies = load_studies()
    for st in studies:
        item = json.loads(meta_path(root, st, "item").read_text(encoding="utf-8"))
        bundles = json.loads(meta_path(root, st, "bundles").read_text(encoding="utf-8"))
        md = item.get("metadata", {})
        vals = lambda k: [x.get("value") for x in md.get(k, [])]  # noqa: E731
        if item.get("uuid") != st["item_uuid"]:
            die(f"{st['handle']}: item uuid {item.get('uuid')} != {st['item_uuid']}")
        if item.get("handle") != st["handle"]:
            die(f"{st['handle']}: handle {item.get('handle')}")
        if vals("dc.rights") != [CC0_RIGHTS]:
            die(f"{st['handle']}: dc.rights {vals('dc.rights')} is not exactly ['{CC0_RIGHTS}']")
        if vals("dc.rights.uri") != [CC0_URI]:
            die(f"{st['handle']}: dc.rights.uri {vals('dc.rights.uri')}")
        if st["doi"] not in vals("dc.identifier.doi"):
            die(f"{st['handle']}: doi {vals('dc.identifier.doi')} lacks {st['doi']}")
        found = None
        for b in bundles["_embedded"]["bundles"]:
            if b.get("name") != "ORIGINAL":
                continue
            for bs in b["_embedded"]["bitstreams"]["_embedded"]["bitstreams"]:
                if bs["uuid"] == st["bitstream_uuid"]:
                    found = bs
        if found is None:
            die(f"{st['handle']}: bitstream {st['bitstream_uuid']} not in ORIGINAL bundle")
        cs = found.get("checkSum", {})
        if (found.get("sizeBytes"), cs.get("checkSumAlgorithm"), cs.get("value"), found.get("name")) != (
            st["size_bytes"],
            "MD5",
            st["md5"],
            st["file_name"],
        ):
            die(f"{st['handle']}: bitstream identity changed: {found.get('name')} {found.get('sizeBytes')} {cs}")
        log(f"meta ok {st['handle']} rights='{CC0_RIGHTS}' doi={st['doi']} bitstream={st['bitstream_uuid']}")
    log(f"check-meta ok: {len(studies)} studies")


# --------------------------------------------------------------------------- CSV reading (shared)


def open_rows(path: Path):
    """Yield (header, row-iterator); the header must contain the required columns."""
    fh = open(path, "r", encoding="utf-8-sig", errors="replace", newline="")
    reader = csv.reader(fh)
    header = next(reader)
    missing = [c for c in REQUIRED_COLUMNS if c not in header]
    if missing:
        fh.close()
        die(f"{path.name}: header lacks {missing}")
    return fh, header, reader


def cmd_check_csv(root: Path) -> None:
    for st in load_studies():
        p = csv_path(root, st)
        fh, header, reader = open_rows(p)
        ci = header.index("argos:calcul-freq")
        n = bad = tok = good = 0
        with fh:
            for row in reader:
                n += 1
                if len(row) != len(header):
                    bad += 1
                    continue
                t = row[ci]
                if t:
                    tok += 1
                    if RE_MHZ.match(t) or RE_HZE.match(t):
                        good += 1
        if n == 0 or good == 0:
            die(f"{st['handle']}: no parseable argos:calcul-freq tokens ({n} rows)")
        if bad > MAX_MALFORMED_SHARE * n:
            die(f"{st['handle']}: {bad} of {n} rows have the wrong field count")
        if tok - good > MAX_UNPARSED_SHARE * tok:
            die(f"{st['handle']}: {tok - good} of {tok} non-empty calcul-freq tokens unparseable")
        log(f"csv ok {st['handle']} rows={n} malformed={bad} nonempty_freq={tok} parseable={good}")
    log("check-csv ok")


# --------------------------------------------------------------------------- build path (Decimal)


def b_parse(token: str):
    """Return (Decimal Hz, form) or (None, 'unparsed')."""
    m = RE_MHZ.match(token)
    if m:
        return Decimal(token) * 1_000_000, "mhz"
    m = RE_HZE.match(token)
    if m:
        return Decimal(token), "hz_e"
    return None, "unparsed"


def build_study(path: Path, num: int, min_values: int = MIN_VALUES):
    """Return (kept_samples, stats). kept_samples: list of dicts with name, values (floats), meta."""
    fh, header, reader = open_rows(path)
    ix = {c: header.index(c) for c in REQUIRED_COLUMNS}
    st = Counter()
    forms = defaultdict(Counter)
    groups: dict[tuple[str, str], list] = defaultdict(list)
    taxa: dict[tuple[str, str], str] = {}
    per_key_drops: dict[tuple[str, str], Counter] = defaultdict(Counter)
    with fh:
        for row in reader:
            st["rows"] += 1
            if len(row) != len(header):
                st["malformed_rows"] += 1
                continue
            ts, ev = row[ix["timestamp"]], row[ix["event-id"]]
            tag, ind = row[ix["tag-local-identifier"]], row[ix["individual-local-identifier"]]
            if not RE_TS.match(ts) or not RE_EVENT.match(ev) or not tag:
                st["malformed_rows"] += 1
                continue
            if row[ix["sensor-type"]] != EXPECTED_SENSOR:
                st["non_argos_rows"] += 1
                continue
            tok = row[ix["argos:calcul-freq"]]
            if tok == "":
                st["empty"] += 1
                continue
            st["nonempty_tokens"] += 1
            hz, form = b_parse(tok)
            if hz is None:
                st["unparsed"] += 1
                continue
            if hz == PLACEHOLDER_HZ:
                st["placeholder"] += 1
                per_key_drops[(tag, ind)]["placeholder"] += 1
                continue
            if hz < LO_HZ or hz > HI_HZ:
                st["out_of_range"] += 1
                per_key_drops[(tag, ind)]["out_of_range_above" if hz > HI_HZ else "out_of_range_below"] += 1
                continue
            st["in_range"] += 1
            key = (tag, ind)
            groups[key].append((ts, int(ev), hz, form))
            taxa.setdefault(key, row[ix["individual-taxon-canonical-name"]])
    if st["malformed_rows"] > MAX_MALFORMED_SHARE * max(1, st["rows"]):
        die(f"{path.name}: {st['malformed_rows']} malformed of {st['rows']} rows")
    if st["unparsed"] > MAX_UNPARSED_SHARE * max(1, st["nonempty_tokens"]):
        die(f"{path.name}: {st['unparsed']} unparsed of {st['nonempty_tokens']} non-empty tokens")

    kept, excluded = [], []
    for key in sorted(groups):
        recs = sorted(groups[key], key=lambda r: (r[0], r[1]))
        vals, seen_ts, seen_vals = [], None, set()
        dup = same_ts_distinct = 0
        fc = Counter()
        for ts, ev, hz, form in recs:
            if ts != seen_ts:
                seen_ts, seen_vals = ts, set()
            elif hz in seen_vals:
                dup += 1
                continue
            else:
                same_ts_distinct += 1
            seen_vals.add(hz)
            vals.append((ts, hz))
            fc[form] += 1
        st["duplicate_rows"] += dup
        n = len(vals)
        off = sum(1 for _, hz in vals if (hz * 10) != (hz * 10).to_integral_value())
        tenth = sum(1 for _, hz in vals if (hz * 10) == (hz * 10).to_integral_value() and int(hz * 10) % 10 != 0)
        distinct = len({hz for _, hz in vals})
        share = tenth / n if n else 0.0
        reasons = []
        if off:
            reasons.append("off_0.1Hz_lattice")
        elif share < MIN_TENTH_SHARE:
            reasons.append("coarser_than_0.1Hz_lattice")
        if n < min_values:
            reasons.append("below_min_values")
        if distinct < MIN_DISTINCT:
            reasons.append("degenerate_distinct")
        info = {
            "tag": key[0],
            "individual": key[1],
            "values": n,
            "duplicates_dropped": dup,
            "off_lattice_values": off,
            "tenth_digit_share": round(share, 4),
            "distinct_values": distinct,
            "placeholder_dropped": per_key_drops[key]["placeholder"],
            "out_of_range_above_dropped": per_key_drops[key]["out_of_range_above"],
            "out_of_range_below_dropped": per_key_drops[key]["out_of_range_below"],
        }
        if reasons:
            info["reasons"] = reasons
            excluded.append(info)
            st["excluded_deployments"] += 1
            st["excluded_values"] += n
            continue
        floats = [float(hz) for _, hz in vals]
        mode_share = Counter(floats).most_common(1)[0][1] / n
        kept.append(
            {
                "name": sample_name(num, key[0], key[1]),
                "floats": floats,
                "meta": dict(
                    info,
                    taxon=taxa[key],
                    first_timestamp=vals[0][0],
                    last_timestamp=vals[-1][0],
                    same_timestamp_distinct=same_ts_distinct,
                    token_forms=dict(sorted(fc.items())),
                    mode_share=round(mode_share, 4),
                    fill_flag=mode_share >= 0.8,
                ),
            }
        )
        st["kept_deployments"] += 1
        st["kept_values"] += n
    st["deployments_seen"] = len(groups)
    return kept, {"counts": dict(sorted(st.items())), "excluded_deployments": excluded}


def write_outputs(root: Path, studies: list[dict], min_values: int = MIN_VALUES) -> dict:
    samples_dir = root / "samples" / DATASET_ID
    index_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    if samples_dir.exists():
        shutil.rmtree(samples_dir)
    (samples_dir / SERIES_ID).mkdir(parents=True)
    index_dir.mkdir(parents=True, exist_ok=True)
    filt_dir.mkdir(parents=True, exist_ok=True)
    rows, per_study, names = [], {}, set()
    totals = Counter()
    for st in sorted(studies, key=lambda s: s["num"]):
        kept, stats = build_study(csv_path(root, st), st["num"], min_values)
        per_study[st["handle"]] = dict(stats, doi=st["doi"], file_name=st["file_name"])
        for k, v in stats["counts"].items():
            totals[k] += v
        for smp in kept:
            if smp["name"] in names:
                die(f"sample name collision {smp['name']}")
            names.add(smp["name"])
            raw = struct.pack(f"<{len(smp['floats'])}d", *smp["floats"])
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{smp['name']}"
            (root / rel).write_bytes(raw)
            stored = struct.unpack(f"<{len(smp['floats'])}d", raw)
            row = {
                "dataset_id": DATASET_ID,
                "series_id": SERIES_ID,
                "sample_path": rel,
                "numeric_kind": "float",
                "bit_width": 64,
                "float_format": "ieee754",
                "endianness": "little",
                "element_size_bytes": 8,
                "sample_size_bytes": len(raw),
                "value_count": len(stored),
                "sha256": hashlib.sha256(raw).hexdigest(),
                "min": min(stored),
                "max": max(stored),
                "study_handle": st["handle"],
                "study_doi": st["doi"],
            }
            row.update(smp["meta"])
            rows.append(row)
        log(
            f"study {st['handle']}: rows={stats['counts'].get('rows', 0)} in_range={stats['counts'].get('in_range', 0)} "
            f"deployments seen={stats['counts'].get('deployments_seen', 0)} kept={stats['counts'].get('kept_deployments', 0)} "
            f"kept_values={stats['counts'].get('kept_values', 0)}"
        )
    with open(index_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = [r["value_count"] for r in rows]
    summary = {
        "dataset_id": DATASET_ID,
        "series_id": SERIES_ID,
        "sample_count": len(rows),
        "total_values": sum(counts),
        "total_size_bytes": sum(r["sample_size_bytes"] for r in rows),
        "values_per_sample_min": min(counts) if counts else 0,
        "values_per_sample_median": statistics.median(counts) if counts else 0,
        "values_per_sample_max": max(counts) if counts else 0,
        "studies_contributing": len({r["study_handle"] for r in rows}),
        "fill_flagged_samples": sum(1 for r in rows if r["fill_flag"]),
        "totals": dict(sorted(totals.items())),
        "per_study": per_study,
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(summary, indent=1, sort_keys=True), encoding="utf-8")
    return summary


def cmd_build(root: Path) -> None:
    studies = load_studies()
    for st in studies:
        p = csv_path(root, st)
        if not p.is_file() or p.stat().st_size != st["size_bytes"]:
            die(f"missing or wrong-size local file {p} (run download.sh)")
    s = write_outputs(root, studies)
    log(
        "build summary: "
        + json.dumps({k: v for k, v in s.items() if k not in ("per_study",)}, sort_keys=True)
    )
    if s["sample_count"] == 0:
        die("no deployment survived the rules")


# --------------------------------------------------------------------------- verify path (Fraction / int)


def v_tenths(token: str):
    """Independent token parser: return Fraction of deci-Hz (Hz*10), or None if not a valid token."""
    if token.startswith("401.") and "E" not in token:
        frac = token[4:]
        if not (1 <= len(frac) <= 10) or not frac.isdigit():
            return None
        return Fraction(int("401" + frac) * 10**7, 10 ** len(frac))
    if token.startswith("4.") and token.endswith("E8"):
        frac = token[2:-2]
        if not (1 <= len(frac) <= 12) or not frac.isdigit():
            return None
        return Fraction(int("4" + frac) * 10**9, 10 ** len(frac))
    return None


def verify_study(path: Path, num: int, min_values: int = MIN_VALUES):
    """Return dict name -> (list of int deci-Hz, meta) for kept deployments, plus drop counters."""
    with open(path, "rb") as fb:
        text = fb.read().decode("utf-8", errors="replace")
    if text.startswith("\ufeff"):
        text = text[1:]
    reader = csv.reader(text.splitlines())
    header = next(reader)
    pos = {c: i for i, c in enumerate(header)}
    for c in REQUIRED_COLUMNS:
        if c not in pos:
            raise AssertionError(f"{path.name}: header lacks {c}")
    c_ts, c_ev, c_f = pos["timestamp"], pos["event-id"], pos["argos:calcul-freq"]
    c_s, c_t, c_i = pos["sensor-type"], pos["tag-local-identifier"], pos["individual-local-identifier"]
    dep = defaultdict(list)
    drops = Counter()
    for row in reader:
        if len(row) != len(header):
            drops["malformed_rows"] += 1
            continue
        if not RE_TS.match(row[c_ts]) or not row[c_ev].isdigit() or not row[c_t]:
            drops["malformed_rows"] += 1
            continue
        if row[c_s] != EXPECTED_SENSOR:
            drops["non_argos_rows"] += 1
            continue
        t = row[c_f]
        if not t:
            drops["empty"] += 1
            continue
        q = v_tenths(t)
        if q is None:
            drops["unparsed"] += 1
            continue
        if q == PLACEHOLDER_HZ * 10:
            drops["placeholder"] += 1
            continue
        if not (LO_HZ * 10 <= q <= HI_HZ * 10):
            drops["out_of_range"] += 1
            continue
        dep[(row[c_t], row[c_i])].append((row[c_ts], int(row[c_ev]), q))
    out = {}
    for (tag, ind), recs in dep.items():
        recs.sort(key=lambda r: (r[0], r[1]))
        kept_q = []
        last_ts, here = object(), []
        for ts, _, q in recs:
            if ts != last_ts:
                last_ts, here = ts, []
            if q in here:
                drops["duplicate_rows"] += 1
                continue
            here.append(q)
            kept_q.append(q)
        if any(q.denominator != 1 for q in kept_q):
            continue
        ints = [int(q) for q in kept_q]
        if len(ints) < min_values or len(set(ints)) < MIN_DISTINCT:
            continue
        if sum(1 for v in ints if v % 10) < MIN_TENTH_SHARE * len(ints):
            continue
        out[sample_name(num, tag, ind)] = ints
    return out, drops


def cmd_verify(root: Path, manifest: Path) -> None:
    import tomllib

    studies = load_studies()
    for st in studies:
        p = csv_path(root, st)
        if p.stat().st_size != st["size_bytes"]:
            die(f"{p} size changed")
        h = hashlib.md5()
        with open(p, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
        if h.hexdigest() != st["md5"]:
            die(f"{p} md5 changed")
    index_path = root / "index" / DATASET_ID / "samples.jsonl"
    rows = [json.loads(line) for line in index_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    by_path = {r["sample_path"]: r for r in rows}
    if len(by_path) != len(rows):
        die("duplicate sample_path in index")
    expected = {}
    drops_total = Counter()
    for st in studies:
        out, drops = verify_study(csv_path(root, st), st["num"])
        drops_total.update(drops)
        for name, ints in out.items():
            rel = f"samples/{DATASET_ID}/{SERIES_ID}/{name}"
            if rel in expected:
                die(f"name collision {rel}")
            expected[rel] = (ints, st["handle"])
    on_disk = {
        f"samples/{DATASET_ID}/{SERIES_ID}/{p.name}" for p in (root / "samples" / DATASET_ID / SERIES_ID).iterdir()
    }
    if set(expected) != set(by_path) or set(expected) != on_disk:
        die(
            f"sample set mismatch: expected {len(expected)}, index {len(by_path)}, disk {len(on_disk)}; "
            f"missing={sorted(set(expected) - set(by_path))[:5]} extra={sorted(set(by_path) - set(expected))[:5]}"
        )
    total_bytes = total_values = 0
    counts = []
    for rel, (ints, handle) in sorted(expected.items()):
        r = by_path[rel]
        floats = [v / 10 for v in ints]  # int / int true division: correctly rounded double
        raw = struct.pack(f"<{len(floats)}d", *floats)
        disk = (root / rel).read_bytes()
        if disk != raw:
            die(f"{rel}: bytes differ from independent re-derivation")
        if not all(LO_HZ <= x <= HI_HZ and x != PLACEHOLDER_HZ for x in floats):
            die(f"{rel}: value outside range or placeholder")
        if len(set(floats)) < MIN_DISTINCT:
            die(f"{rel}: degenerate (fewer than {MIN_DISTINCT} distinct values)")
        checks = {
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(raw),
            "value_count": len(floats),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "min": min(floats),
            "max": max(floats),
            "study_handle": handle,
            "distinct_values": len(set(ints)),
        }
        for k, v in checks.items():
            if r.get(k) != v:
                die(f"{rel}: index {k}={r.get(k)!r} != {v!r}")
        total_bytes += len(raw)
        total_values += len(floats)
        counts.append(len(floats))
    med = statistics.median(counts)
    if not (total_values >= 10_000 or total_bytes >= 100_000) or med < 1000:
        die(f"floors failed: values={total_values} bytes={total_bytes} median={med}")
    man = tomllib.loads(manifest.read_text(encoding="utf-8"))
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest lacks the series")
    if (ser[0]["sample_count"], ser[0]["total_size_bytes"]) != (len(counts), total_bytes):
        die(
            f"manifest sample_count/total_size_bytes {ser[0]['sample_count']}/{ser[0]['total_size_bytes']} "
            f"!= realized {len(counts)}/{total_bytes}"
        )
    log(
        f"verify ok: samples={len(counts)} values={total_values} bytes={total_bytes} "
        f"median={med} min={min(counts)} max={max(counts)} studies={len({h for _, h in expected.values()})} "
        f"drops={dict(sorted(drops_total.items()))}"
    )


# --------------------------------------------------------------------------- selftest


def cmd_selftest() -> None:
    import random

    rng = random.Random(7)
    tmp = Path(tempfile.mkdtemp(prefix="argos_freq_selftest_"))
    try:
        header = REQUIRED_COLUMNS[:2] + ["visible", "argos:calcul-freq", "sensor-type"] + REQUIRED_COLUMNS[4:]
        ev = [1000]

        def row(ts, tok, tag, ind, sensor=EXPECTED_SENSOR):
            ev[0] += 1
            return [str(ev[0]), ts, "true", tok, sensor, tag, ind, "Testus avis"]

        def ts_of(i):
            return f"2010-01-{1 + i // 1440:02d} {(i // 60) % 24:02d}:{i % 60:02d}:00.000"

        rows = []
        expect = {}
        # deployment A: MHz 7-decimal tokens (trailing zeros stripped), placeholders, empties, dups, out-of-range
        a = []
        for i in range(30):
            hz10 = 4016_700_000 + rng.randrange(0, 50_000)
            mhz = Decimal(hz10) / Decimal(10**7)
            tok = format(mhz.normalize(), "f")
            rows.append(row(ts_of(i), tok, "11", "bird A"))
            a.append(hz10)
            if i % 7 == 0:
                rows.append(row(ts_of(i), tok, "11", "bird A"))  # exact duplicate (same ts, same value)
            if i % 9 == 0:
                rows.append(row(ts_of(i), "401.65", "11", "bird A"))
                rows.append(row(ts_of(i), "", "11", "bird A"))
                rows.append(row(ts_of(i), "401.7012345", "11", "bird A"))
        expect[sample_name(5, "11", "bird A")] = a
        # deployment B: Java E-notation Hz, 0.1 Hz lattice, includes '4.0165E8'; same-ts distinct value kept
        b = []
        for i in range(25):
            hz10 = 4016_600_000 + rng.randrange(0, 90_000)
            d = (Decimal(hz10) / 10).normalize()
            mant = (d / Decimal(10**8)).normalize()
            tok = format(mant, "f") + "E8"
            rows.append(row(ts_of(i), tok, "22", "fox/B"))
            b.append(hz10)
            if i == 3:
                rows.append(row(ts_of(i), "4.0165E8", "22", "fox/B"))
        hz10x = 4016_612_343
        rows.append(row(ts_of(3), "4.016612343E8", "22", "fox/B"))
        b.insert(4, hz10x)
        expect[sample_name(5, "22", "fox/B")] = b
        # deployment C: 0.01 Hz lattice -> excluded
        for i in range(25):
            rows.append(row(ts_of(i), f"4.01670{rng.randrange(1000, 9999)}1E8", "33", "C"))
        # deployment D: 1 Hz lattice -> excluded
        for i in range(25):
            rows.append(row(ts_of(i), f"4.01670{rng.randrange(100, 999)}E8", "44", "D"))
        # deployment E: too short
        for i in range(5):
            rows.append(row(ts_of(i), "401.6712345", "55", "E"))
        # non-argos row and unparsed token (prefix-stripped form)
        rows.append(row(ts_of(1), "401.6612345", "11", "bird A", sensor="gps"))
        rows.append(row(ts_of(2), "671234.5", "66", "F"))
        rng.shuffle(rows)
        p = tmp / "downloads" / DATASET_ID / "csv"
        p.mkdir(parents=True)
        with open(p / "move5.csv", "w", encoding="utf-8", newline="") as fh:
            fh.write("\ufeff")
            w = csv.writer(fh, lineterminator="\n")
            w.writerow(header)
            w.writerows(rows)
        global MAX_UNPARSED_SHARE
        saved = MAX_UNPARSED_SHARE
        MAX_UNPARSED_SHARE = 0.05  # the synthetic file has 1 unparsed token out of ~126
        try:
            kept, stats = build_study(p / "move5.csv", 5, min_values=20)
            vout, vdrops = verify_study(p / "move5.csv", 5, min_values=20)
        finally:
            MAX_UNPARSED_SHARE = saved
        got = {k["name"]: k for k in kept}
        assert set(got) == set(expect) == set(vout), (set(got), set(expect), set(vout))
        for name, ints in expect.items():
            # expected order: by (timestamp, event-id); the inserted same-ts value of B has a higher event id
            exp_sorted = ints
            assert vout[name] == exp_sorted, (name, vout[name][:6], exp_sorted[:6])
            assert got[name]["floats"] == [v / 10 for v in exp_sorted], name
            assert all(float(Decimal(v) / 10) == v / 10 for v in exp_sorted)
        c = stats["counts"]
        assert c["placeholder"] == 5, c
        assert c["empty"] == 4 and c["out_of_range"] == 4 and c["non_argos_rows"] == 1 and c["unparsed"] == 1, c
        assert c["duplicate_rows"] == 5, c
        reasons = {(e["tag"], tuple(e["reasons"])) for e in stats["excluded_deployments"]}
        assert reasons == {
            ("33", ("off_0.1Hz_lattice",)),
            ("44", ("coarser_than_0.1Hz_lattice",)),
            ("55", ("below_min_values", "degenerate_distinct")),
        }, reasons
        assert vdrops["duplicate_rows"] == 5 and vdrops["placeholder"] == 5, vdrops
        # token parsers agree on edge cases
        for tok, hz10 in [("401.65", 4016500000), ("4.0165E8", 4016500000), ("401.6531393", 4016531393),
                          ("4.016777772E8", 4016777772), ("401.6", 4016000000)]:
            assert b_parse(tok)[0] * 10 == hz10 and v_tenths(tok) == hz10, tok
        assert v_tenths("4.0167837071E8") == Fraction(40167837071, 10) and b_parse("653194.9")[0] is None
        assert v_tenths("4.02E8") == 4020000000 and v_tenths("401.") is None
        log("selftest ok")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["selftest", "check-meta", "check-csv", "build", "verify"])
    ap.add_argument("--data-root", type=Path)
    ap.add_argument("--manifest", type=Path)
    a = ap.parse_args()
    if a.cmd == "selftest":
        cmd_selftest()
        return
    if a.data_root is None:
        die("--data-root required")
    root = a.data_root
    if a.cmd == "check-meta":
        cmd_check_meta(root)
    elif a.cmd == "check-csv":
        cmd_check_csv(root)
    elif a.cmd == "build":
        cmd_build(root)
    elif a.cmd == "verify":
        if a.manifest is None:
            die("--manifest required")
        cmd_verify(root, a.manifest)


if __name__ == "__main__":
    os.umask(0o022)
    main()
