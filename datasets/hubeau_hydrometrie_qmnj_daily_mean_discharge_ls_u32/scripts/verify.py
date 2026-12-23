#!/usr/bin/env python3
"""Independent re-derivation and checks for the Hub'Eau QmnJ uint32 recipe.

Uses a regex line parser (no csv module) and exact integer arithmetic on the
decimal text (no Decimal) to re-apply the build rules, then compares every
sample byte for byte and checks the index, the station decisions, the gap
sidecar, degeneracy, floors and the manifest totals.
"""
import argparse
import array
import datetime as dt
import gzip
import hashlib
import json
import re
import statistics
import sys
import tomllib
from pathlib import Path

DATASET_ID = "hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32"
SERIES_ID = "qmnj_daily_mean_discharge_ls_u32"
BATCH = 100
ROW = re.compile(r'^"([0-9A-Z]{10})";"(\d{4})-(\d{2})-(\d{2})";"([^"]*)";"(\d*)";"(\d*)"$')
NUM = re.compile(r"^(-?)(\d+)(?:\.(\d+))?(?:[eE]([-+]?\d+))?$")
HEADER = '"code_station";"date_obs_elab";"resultat_obs_elab";"code_statut";"code_qualification"'


def exact_integer(text: str):
    """Return the exact integer value of decimal text, or None if fractional."""
    m = NUM.match(text)
    if not m:
        raise ValueError(f"bad number {text!r}")
    sign, whole, frac, exp = m.groups()
    frac = frac or ""
    digits = int(whole + frac)
    shift = (int(exp) if exp else 0) - len(frac)
    if shift >= 0:
        value = digits * 10 ** shift
    else:
        div = 10 ** (-shift)
        if digits % div:
            return None
        value = digits // div
    return -value if sign else value


def pair_identities(cands):
    """Exact identical non-zero same-date value counts for all station pairs (per-day merge)."""
    events: dict[int, dict[int, list[int]]] = {}
    out: dict[tuple[int, int], int] = {}
    # process in decades to bound memory
    lo = min(c["ords"][0] for c in cands)
    hi = max(c["ords"][-1] for c in cands)
    ptr = [0] * len(cands)
    step = 3653
    start = lo
    while start <= hi:
        stop = start + step
        events = {}
        for k, c in enumerate(cands):
            o, v = c["ords"], c["vals"]
            j = ptr[k]
            while j < len(o) and o[j] < stop:
                if v[j] != 0:
                    events.setdefault(o[j], {}).setdefault(v[j], []).append(k)
                j += 1
            ptr[k] = j
        for per_day in events.values():
            for ks in per_day.values():
                for x in range(len(ks)):
                    for y in range(x + 1, len(ks)):
                        out[(ks[x], ks[y])] = out.get((ks[x], ks[y]), 0) + 1
        start = stop
    return out


def fail(msg: str):
    print(f"VERIFY FAILED: {msg}")
    sys.exit(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--recipe-dir", required=True)
    a = ap.parse_args()
    data = Path(a.data_dir)
    recipe = Path(a.recipe_dir)
    dl = data / "downloads" / DATASET_ID
    sdir = data / "samples" / DATASET_ID / SERIES_ID
    filt = data / "filtered" / DATASET_ID

    lines = (recipe / "stations.tsv").read_text(encoding="utf-8").splitlines()
    stations = [dict(zip(lines[0].split("\t"), l.split("\t"))) for l in lines[1:] if l]
    index = [json.loads(l) for l in (data / "index" / DATASET_ID / "samples.jsonl").read_text(encoding="utf-8").splitlines() if l]
    by_code = {r["code_station"]: r for r in index}
    if len(by_code) != len(index):
        fail("duplicate stations in index")
    dec_lines = (filt / "station_decisions.tsv").read_text(encoding="utf-8").splitlines()
    dec_cols = dec_lines[0].split("\t")
    decisions = {d["code_station"]: d for d in (dict(zip(dec_cols, l.split("\t"))) for l in dec_lines[1:] if l)}
    if len(decisions) != len(stations):
        fail(f"decisions cover {len(decisions)} of {len(stations)} stations")
    gap_count: dict[str, int] = {}
    for l in (filt / "gaps.tsv").read_text(encoding="utf-8").splitlines()[1:]:
        code = l.split("\t")[0]
        gap_count[code] = gap_count.get(code, 0) + 1

    kept = []
    cands = []
    for b in range((len(stations) + BATCH - 1) // BATCH):
        bdir = dl / "batches" / f"b{b:03d}"
        meta = json.loads((bdir / "DONE").read_text(encoding="utf-8"))
        rows: dict[str, list] = {}
        for page in meta["pages"]:
            raw = (bdir / page["file"]).read_bytes()
            if hashlib.sha256(raw).hexdigest() != page["sha256"]:
                fail(f"page hash mismatch {bdir / page['file']}")
            if raw[:2] == b"\x1f\x8b":
                raw = gzip.decompress(raw)
            text = raw.decode("utf-8").split("\n")
            if text and text[-1] == "":
                text.pop()
            if not text:
                continue
            if text[0].rstrip("\r") != HEADER:
                fail(f"header {bdir / page['file']}")
            for l in text[1:]:
                m = ROW.match(l.rstrip("\r"))
                if not m:
                    fail(f"row {l[:100]!r} in {bdir / page['file']}")
                rows.setdefault(m.group(1), []).append(m.groups())
        for st in stations[b * BATCH:(b + 1) * BATCH]:
            code = st["code_station"]
            rs = rows.pop(code, [])
            vals, ords = [], []
            bad = 0
            last = None
            n_empty = n_nv = 0
            for _, y, mo, d, v, statut, q in rs:
                o = dt.date(int(y), int(mo), int(d)).toordinal()
                if last is not None and o <= last:
                    fail(f"{code}: non-increasing dates")
                last = o
                if v == "":
                    n_empty += 1
                    continue
                if statut != "16":
                    n_nv += 1
                    continue
                x = exact_integer(v)
                if x is None or x < 0 or x >= 1 << 32:
                    bad += 1
                    continue
                vals.append(x)
                ords.append(o)
            ok = (rs and st["type_station"] != "FICTIVE" and bad == 0 and len(vals) >= 3650
                  and max(vals) >= 65536 and len(set(vals)) >= 100)
            dec = decisions.get(code)
            if dec is None:
                fail(f"{code}: no decision row")
            if not ok and dec["decision"] == "kept":
                fail(f"{code}: decision kept but re-derivation rejects it")
            if ok and dec["decision"] != "kept" and dec["reason"] != "copy_of_longer_station":
                fail(f"{code}: decision {dec['decision']}/{dec['reason']} disagrees with re-derivation")
            if int(dec["rows_total"]) != len(rs) or int(dec["rows_empty"]) != n_empty or int(dec["rows_not_validated"]) != n_nv:
                fail(f"{code}: decision row counts disagree")
            if not ok:
                if code in by_code:
                    fail(f"{code}: rejected station present in index")
                continue
            cands.append({"code": code, "ords": array.array("i", ords), "vals": array.array("I", vals),
                          "rs_n": len(rs), "n_empty": n_empty, "n_nv": n_nv})
        if rows:
            fail(f"batch {b}: rows for unrequested stations {sorted(rows)[:5]}")
        print(f"batch {b}: parsed ok (candidates so far {len(cands)})", flush=True)

    pairs = pair_identities(cands)
    rank = sorted(range(len(cands)), key=lambda k: (-len(cands[k]["vals"]), k))
    kept_set: list[int] = []
    copies = {}
    for k in rank:
        hits = [(pairs.get((min(k, t), max(k, t)), 0), t) for t in kept_set]
        hits = [(e, t) for e, t in hits if 2 * e >= len(cands[k]["vals"])]
        if hits:
            e, t = max(hits, key=lambda h: (h[0], -rank.index(h[1])))
            copies[k] = (cands[t]["code"], e)
        else:
            kept_set.append(k)
    print(f"copy rule: {len(copies)} stations are copies", flush=True)
    for k, c in enumerate(cands):
        code = c["code"]
        dec = decisions[code]
        if k in copies:
            src, e = copies[k]
            if dec["decision"] != "rejected" or dec["reason"] != "copy_of_longer_station" or dec["copy_of"] != src \
                    or int(dec["identical_values"]) != e:
                fail(f"{code}: expected copy of {src} ({e} identical), decision row says {dec}")
            if code in by_code:
                fail(f"{code}: copy station present in index")
            continue
        if dec["decision"] != "kept":
            fail(f"{code}: re-derivation keeps it but decision is {dec['reason']}")
        if True:  # kept station: full re-derivation checks
            ords, vals, rs = list(c["ords"]), list(c["vals"]), range(c["rs_n"])
            n_empty, n_nv = c["n_empty"], c["n_nv"]
            r = by_code.get(code)
            if r is None:
                fail(f"{code}: kept station missing from index")
            payload = b"".join(x.to_bytes(4, "little") for x in vals)
            path = data / r["sample_path"]
            if path.parent != sdir or path.name != f"{code}.bin":
                fail(f"{code}: unexpected sample path {r['sample_path']}")
            if path.read_bytes() != payload:
                fail(f"{code}: sample bytes differ from re-derivation")
            gaps = sum(1 for p, n in zip(ords, ords[1:]) if n - p > 1)
            expect = {
                "dataset_id": DATASET_ID, "series_id": SERIES_ID, "numeric_kind": "uint", "bit_width": 32,
                "endianness": "little", "element_size_bytes": 4, "sample_size_bytes": len(payload),
                "value_count": len(vals), "sha256": hashlib.sha256(payload).hexdigest(),
                "min": min(vals), "max": max(vals), "distinct": len(set(vals)),
                "first_date": dt.date.fromordinal(ords[0]).isoformat(), "last_date": dt.date.fromordinal(ords[-1]).isoformat(),
                "span_days": ords[-1] - ords[0] + 1, "missing_days": ords[-1] - ords[0] + 1 - len(vals), "gap_runs": gaps,
                "rows_total": len(rs), "rows_empty": n_empty, "rows_not_validated": n_nv,
            }
            for field, v in expect.items():
                if r.get(field) != v:
                    fail(f"{code}: index {field}={r.get(field)!r} expected {v!r}")
            if gap_count.get(code, 0) != gaps:
                fail(f"{code}: gaps.tsv has {gap_count.get(code, 0)} runs, expected {gaps}")
            kept.append(len(vals))

    if len(kept) != len(index):
        fail(f"index has {len(index)} rows, re-derived {len(kept)}")
    files = sorted(p.name for p in sdir.iterdir())
    if files != sorted(f"{r['code_station']}.bin" for r in index):
        fail("sample directory contains files not in the index")
    total = sum(kept)
    med = statistics.median(kept)
    if total < 10000 or med < 1000:
        fail(f"floors: total={total} median={med}")
    man = tomllib.loads((recipe / "manifest.toml").read_text(encoding="utf-8"))
    series = [s for s in man["series"] if s["id"] == SERIES_ID][0]
    if series["sample_count"] != len(index) or series["total_size_bytes"] != 4 * total:
        fail(f"manifest sample_count/total_size_bytes {series['sample_count']}/{series['total_size_bytes']} "
             f"!= realized {len(index)}/{4 * total}")
    print(json.dumps({"verify": "ok", "samples": len(index), "values": total, "bytes": 4 * total,
                      "median_values": med, "min_values": min(kept), "max_values": max(kept)}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
