#!/usr/bin/env python3
"""Build and verify ncei_itrdb_tree_ring_width_um_u16 from local files only.

build:  parse every pinned ITRDB .rwl file, keep the 0.001-mm (-9999 marker)
        files that parse strictly, and emit per-file uint16 ring-width samples
        plus int32 (start_year, ring_count) series-layout auxiliaries.
verify: re-classify every source file, re-derive every sample byte-for-byte,
        and check index fields, manifest totals and degeneracy rules.
"""

import argparse
import csv
import hashlib
import json
import os
import shutil
import statistics
import sys
import tomllib
from array import array

sys.dont_write_bytecode = True  # keep scripts/ free of __pycache__
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tucson import TucsonError, classify_precision, parse_tucson  # noqa: E402

DATASET_ID = "ncei_itrdb_tree_ring_width_um_u16"
PRIMARY = "itrdb_ring_width_um_u16"
LAYOUT = "itrdb_series_layout_i32"
# A whole-site median below 0.1 mm in a file flagged as 0.001 mm is treated as
# a likely mislabeled 0.01-mm file and excluded (scale homogeneity).
MIN_SITE_MEDIAN_UM = 100
MIN_GLOBAL_FRACTION_ABOVE_255 = 0.60
# Declared variable (NCEI paleo-search cvWhat of the exact dataFile) required.
TRW_VARIABLE = "physical property>width>total ring width"
# Licenses NCEI's contribution guide allows; an empty value is a legacy study
# without a per-study declaration (kept, documented in the manifest).
ALLOWED_LICENSES = {
    "creativecommons.org/publicdomain/zero/1.0": "CC0-1.0",
    "creativecommons.org/licenses/by/4.0": "CC-BY-4.0",
}
# Quantity plausibility: raw ring widths vary strongly year to year; density,
# blue-intensity and similar series do not.
CV_MIN_RINGS = 20
MIN_MEDIAN_SERIES_CV = 0.20
# Subset/update studies: share of a file's long series already retained.
NEAR_DUP_MIN_RINGS = 20
NEAR_DUP_FRACTION = 0.80


def u16_bytes(values):
    a = array("H", values)
    assert a.itemsize == 2
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def i32_bytes(values):
    a = array("i", values)
    assert a.itemsize == 4
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


def read_sources(path):
    with open(path, newline="", encoding="utf-8") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def sniff_markers(data):
    toks = data.split()
    return toks.count(b"-9999"), toks.count(b"999")


def stem(row):
    return f"{row['region'].replace('/', '_')}__{row['filename'][:-4]}"


def license_spdx(url):
    """'' for no declaration, an SPDX id for an allowed license, else None."""
    u = url.strip().lower()
    if not u:
        return ""
    for pre in ("https://", "http://"):
        if u.startswith(pre):
            u = u[len(pre):]
    u = u.rstrip("/")
    if u.startswith("www."):
        u = u[4:]
    return ALLOWED_LICENSES.get(u)


def median_series_cv(series_values):
    """Median of population stdev / mean over series with >= CV_MIN_RINGS rings.

    Returns None when no series qualifies (no evidence either way).
    """
    cvs = []
    for vals in series_values:
        if len(vals) < CV_MIN_RINGS:
            continue
        m = sum(vals) / len(vals)
        if m <= 0:
            continue
        cvs.append(statistics.pstdev(vals) / m)
    return statistics.median(cvs) if cvs else None


def near_duplicate_pass(cands):
    """cands: list of (order, value_count, [series value lists]).

    Processes candidates in descending value_count (ties by order) and returns
    {order: (fraction, retained_order_hits)} for files whose long series are
    >= NEAR_DUP_FRACTION already present in retained files.
    """
    retained = {}
    dups = {}
    for order, _vc, series in sorted(cands, key=lambda c: (-c[1], c[0])):
        long_s = [tuple(v) for v in series if len(v) >= NEAR_DUP_MIN_RINGS]
        hits = [retained[t] for t in long_s if t in retained]
        if long_s and len(hits) / len(long_s) >= NEAR_DUP_FRACTION:
            dups[order] = (len(hits) / len(long_s), sorted(set(hits)))
            continue
        for t in long_s:
            retained.setdefault(t, order)
    return dups


def classify_all(data_root, sources):
    """Return [(row, status, reason, parsed, payload, src_sha)] in sources order.

    Status order: parse_reject, precision_*, degenerate, no_metadata,
    declared_not_trw, license_other, suspect_scale, suspect_quantity,
    duplicate (identical payload), near_duplicate (subset/update study), kept.
    """
    rwl_dir = os.path.join(data_root, "downloads", DATASET_ID, "rwl")
    seen = {}
    out = []
    for row in sources:
        path = os.path.join(rwl_dir, row["region"], row["filename"])
        if not os.path.isfile(path):
            raise SystemExit(f"missing local source {path}; run download.sh")
        data = open(path, "rb").read()
        src_sha = hashlib.sha256(data).hexdigest()

        def rec(status, reason, parsed=None, payload=None):
            out.append([row, status, reason, parsed, payload, src_sha])

        try:
            parsed = parse_tucson(data)
        except TucsonError as exc:
            um, cmm = sniff_markers(data)
            hint = "um" if um and not cmm else "cmm" if cmm and not um else "mixed" if um else "none"
            rec("parse_reject", f"{exc} [marker_hint={hint}]")
            continue
        prec = classify_precision(parsed)
        if prec != "um":
            rec(f"precision_{prec}", "end markers not all -9999", parsed)
            continue
        values = [v for s in parsed["series"] for v in s["values"]]
        if min(values) == max(values):
            rec("degenerate", "constant values", parsed)
            continue
        decl = row.get("declared_variable", "<no_metadata>")
        if decl == "<no_metadata>":
            rec("no_metadata", "no NCEI paleo-search study lists this file", parsed)
            continue
        if decl != TRW_VARIABLE:
            rec("declared_not_trw", f"declared variable {decl!r}", parsed)
            continue
        if license_spdx(row.get("data_license_url", "")) is None:
            rec("license_other", f"study license {row['data_license_url']!r}", parsed)
            continue
        med = statistics.median(values)
        if med < MIN_SITE_MEDIAN_UM:
            rec("suspect_scale", f"median {med} um < {MIN_SITE_MEDIAN_UM}", parsed)
            continue
        cv = median_series_cv([s["values"] for s in parsed["series"]])
        if cv is not None and cv < MIN_MEDIAN_SERIES_CV:
            rec("suspect_quantity", f"median series CV {cv:.3f} < {MIN_MEDIAN_SERIES_CV}", parsed)
            continue
        payload = u16_bytes(values)
        h = hashlib.sha256(payload).hexdigest()
        if h in seen:
            rec("duplicate", f"same ring-width payload as {seen[h]}", parsed)
            continue
        seen[h] = f"{row['region']}/{row['filename']}"
        rec("kept", "", parsed, payload)
    cands = [(i, len(r[4]) // 2, [s["values"] for s in r[3]["series"]])
             for i, r in enumerate(out) if r[1] == "kept"]
    for i, (frac, hits) in near_duplicate_pass(cands).items():
        r = out[i]
        names = [f"{out[j][0]['region']}/{out[j][0]['filename']}" for j in hits]
        r[1], r[2], r[4] = "near_duplicate", f"{frac:.2f} of long series already in {names}", None
    return [tuple(r) for r in out]


def layout_values(parsed):
    out = []
    for s in parsed["series"]:
        out.extend((s["start_year"], len(s["values"])))
    return out


def build(data_root, sources_path):
    sources = read_sources(sources_path)
    samples_root = os.path.join(data_root, "samples", DATASET_ID)
    index_dir = os.path.join(data_root, "index", DATASET_ID)
    filt_dir = os.path.join(data_root, "filtered", DATASET_ID)
    for d in (samples_root, index_dir, filt_dir):
        shutil.rmtree(d, ignore_errors=True)
    os.makedirs(os.path.join(samples_root, PRIMARY))
    os.makedirs(os.path.join(samples_root, LAYOUT))
    os.makedirs(index_dir)
    os.makedirs(filt_dir)
    status_counts = {}
    region_counts = {}
    rows_out = []
    above255 = total_vals = 0
    with open(os.path.join(filt_dir, "file_status.jsonl"), "w", encoding="utf-8") as st:
        for row, status, reason, parsed, payload, src_sha in classify_all(data_root, sources):
            status_counts[status] = status_counts.get(status, 0) + 1
            rec = {"region": row["region"], "filename": row["filename"], "status": status,
                   "reason": reason, "source_sha256": src_sha,
                   "study_code": row.get("study_code", ""),
                   "data_license_url": row.get("data_license_url", "")}
            if parsed is not None:
                rec["marker_precision"] = classify_precision(parsed)
                cv = median_series_cv([sr["values"] for sr in parsed["series"]])
                rec["median_series_cv"] = None if cv is None else round(cv, 4)
            if status == "parse_reject":
                print(f"skip {row['region']}/{row['filename']}: {reason}")
            if status == "kept":
                values = [v for s in parsed["series"] for v in s["values"]]
                above255 += sum(1 for v in values if v > 255)
                total_vals += len(values)
                region_counts[row["region"]] = region_counts.get(row["region"], 0) + 1
                name = stem(row) + ".bin"
                p_rel = f"samples/{DATASET_ID}/{PRIMARY}/{name}"
                l_rel = f"samples/{DATASET_ID}/{LAYOUT}/{name}"
                lay = i32_bytes(layout_values(parsed))
                with open(os.path.join(data_root, p_rel), "wb") as fh:
                    fh.write(payload)
                with open(os.path.join(data_root, l_rel), "wb") as fh:
                    fh.write(lay)
                common = {"dataset_id": DATASET_ID, "endianness": "little",
                          "source_url": row["url"], "region": row["region"],
                          "source_file": row["filename"], "source_sha256": src_sha,
                          "series_count": len(parsed["series"]),
                          "study_code": row["study_code"],
                          "declared_variable": row["declared_variable"],
                          "data_license_url": row["data_license_url"],
                          "license_spdx": license_spdx(row["data_license_url"]) or "",
                          "license_basis": ("ncei_study_dataLicenseUrl" if row["data_license_url"]
                                            else "legacy_study_no_declaration")}
                rows_out.append(dict(common, series_id=PRIMARY, sample_path=p_rel,
                                     numeric_kind="uint", bit_width=16, element_size_bytes=2,
                                     sample_size_bytes=len(payload), value_count=len(values),
                                     min_value=min(values), max_value=max(values),
                                     first_year=min(s["start_year"] for s in parsed["series"]),
                                     last_year=max(s["start_year"] + len(s["values"]) - 1
                                                   for s in parsed["series"]),
                                     sha256=hashlib.sha256(payload).hexdigest()))
                rows_out.append(dict(common, series_id=LAYOUT, sample_path=l_rel,
                                     numeric_kind="int", bit_width=32, element_size_bytes=4,
                                     sample_size_bytes=len(lay), value_count=len(lay) // 4,
                                     sha256=hashlib.sha256(lay).hexdigest()))
                rec["series"] = [[s["id"], s["start_year"], len(s["values"])] for s in parsed["series"]]
                rec["value_count"] = len(values)
            st.write(json.dumps(rec, sort_keys=True) + "\n")
    with open(os.path.join(index_dir, "samples.jsonl"), "w", encoding="utf-8") as fh:
        for r in rows_out:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    summary = summarize(rows_out)
    lic = {}
    for r in rows_out:
        if r["series_id"] == PRIMARY:
            k = r["license_spdx"] or "undeclared"
            lic[k] = lic.get(k, 0) + 1
    summary.update({"status_counts": status_counts, "kept_by_region": region_counts,
                    "kept_by_license": lic,
                    "fraction_above_255": above255 / max(total_vals, 1)})
    with open(os.path.join(filt_dir, "build_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, sort_keys=True)
    print(json.dumps(summary, indent=2, sort_keys=True))


def summarize(rows):
    out = {}
    for sid in (PRIMARY, LAYOUT):
        rs = [r for r in rows if r["series_id"] == sid]
        vc = sorted(r["value_count"] for r in rs)
        out[sid] = {"sample_count": len(rs), "total_size_bytes": sum(r["sample_size_bytes"] for r in rs),
                    "value_count": sum(vc), "median_values": statistics.median(vc) if vc else 0,
                    "min_values": vc[0] if vc else 0, "max_values": vc[-1] if vc else 0}
    return out


def independent_decode(data, n_header):
    """Second decoder for verify: regex tokens instead of fixed 6-char fields.

    Skips the first n_header non-blank lines, groups lines by series id, and
    drops each series' final -9999 marker. Returns the flat value list.
    """
    import re
    out = []
    cur_id = None
    cur = []
    nonblank = 0
    for line in re.split(r"\r\n|\r|\n", data.decode("latin-1")):
        line = line.rstrip(" \t\x1a")
        if not line.strip():
            continue
        nonblank += 1
        if nonblank <= n_header:
            continue
        # negative (BCE) years may start in column 8; strip so that one id
        # keeps the same key across the BCE/CE boundary
        sid = (line[:7] if line[7] == "-" else line[:8]).rstrip()
        toks = [int(t) for t in re.findall(r"-?\d+", line[12:])]
        if sid != cur_id:
            if cur:
                if cur[-1] != -9999:
                    raise ValueError("series without -9999 marker")
                out.extend(cur[:-1])
            cur_id, cur = sid, []
        cur.extend(toks)
    if cur:
        if cur[-1] != -9999:
            raise ValueError("series without -9999 marker")
        out.extend(cur[:-1])
    return out


def verify(data_root, sources_path, manifest_path):
    sources = read_sources(sources_path)
    errors = []
    index_path = os.path.join(data_root, "index", DATASET_ID, "samples.jsonl")
    index = [json.loads(l) for l in open(index_path, encoding="utf-8") if l.strip()]
    by_path = {r["sample_path"]: r for r in index}
    if len(by_path) != len(index):
        errors.append("duplicate sample_path in index")
    expected_paths = set()
    above255 = total = 0
    payload_hashes = set()
    kept_series = []
    for row, status, reason, parsed, payload, src_sha in classify_all(data_root, sources):
        if status != "kept":
            continue
        name = stem(row) + ".bin"
        p_rel = f"samples/{DATASET_ID}/{PRIMARY}/{name}"
        l_rel = f"samples/{DATASET_ID}/{LAYOUT}/{name}"
        expected_paths.update((p_rel, l_rel))
        lay_vals = layout_values(parsed)
        lay = i32_bytes(lay_vals)
        for rel, want in ((p_rel, payload), (l_rel, lay)):
            full = os.path.join(data_root, rel)
            if not os.path.isfile(full):
                errors.append(f"missing sample {rel}")
                continue
            got = open(full, "rb").read()
            if got != want:
                errors.append(f"sample bytes differ from re-derivation: {rel}")
            r = by_path.get(rel)
            if r is None:
                errors.append(f"sample not indexed: {rel}")
                continue
            el = r["element_size_bytes"]
            if r["dataset_id"] != DATASET_ID or r["endianness"] != "little" \
                    or r["sample_size_bytes"] != len(got) or r["value_count"] * el != len(got) \
                    or r["sha256"] != hashlib.sha256(got).hexdigest() or r["source_sha256"] != src_sha:
                errors.append(f"index fields wrong for {rel}")
        # independent re-read of the stored primary sample
        stored = array("H")
        stored.frombytes(open(os.path.join(data_root, p_rel), "rb").read())
        if sys.byteorder != "little":
            stored.byteswap()
        src = open(os.path.join(data_root, "downloads", DATASET_ID, "rwl",
                                row["region"], row["filename"]), "rb").read()
        try:
            if independent_decode(src, len(parsed["header"])) != list(stored):
                errors.append(f"independent decode disagrees with stored sample: {p_rel}")
        except (ValueError, IndexError) as exc:
            errors.append(f"independent decode failed for {p_rel}: {exc}")
        if sum(lay_vals[1::2]) != len(stored):
            errors.append(f"layout ring counts do not sum to sample length: {p_rel}")
        if min(stored) == max(stored):
            errors.append(f"constant sample {p_rel}")
        if len(set(stored)) < 16:
            errors.append(f"structurally degenerate sample (<16 distinct values) {p_rel}")
        r = by_path.get(p_rel, {})
        if r.get("min_value") != min(stored) or r.get("max_value") != max(stored):
            errors.append(f"index min/max wrong for {p_rel}")
        h = hashlib.sha256(stored.tobytes()).hexdigest()
        if h in payload_hashes:
            errors.append(f"duplicate payload {p_rel}")
        payload_hashes.add(h)
        above255 += sum(1 for v in stored if v > 255)
        total += len(stored)
        # metadata / license / quantity rules, recomputed from the stored sample
        if row.get("declared_variable") != TRW_VARIABLE:
            errors.append(f"kept file not declared as total ring width: {p_rel}")
        if license_spdx(row.get("data_license_url", "")) is None:
            errors.append(f"kept file with a non-allowed license: {p_rel}")
        if r.get("data_license_url") != row.get("data_license_url") \
                or r.get("study_code") != row.get("study_code"):
            errors.append(f"index license/study fields wrong for {p_rel}")
        series_vals, pos = [], 0
        for n in lay_vals[1::2]:
            series_vals.append(list(stored[pos:pos + n]))
            pos += n
        cv = median_series_cv(series_vals)
        if cv is not None and cv < MIN_MEDIAN_SERIES_CV:
            errors.append(f"median series CV {cv:.3f} < {MIN_MEDIAN_SERIES_CV}: {p_rel}")
        kept_series.append((len(kept_series), len(stored), series_vals))
    # Near-duplicate rule re-checked over the stored kept samples only: no kept
    # file may have >= NEAR_DUP_FRACTION of its long series in larger kept files.
    nd = near_duplicate_pass(kept_series)
    if nd:
        errors.append(f"{len(nd)} kept samples violate the near-duplicate rule")
    extra = set(by_path) - expected_paths
    if extra:
        errors.append(f"{len(extra)} indexed samples not re-derived, e.g. {sorted(extra)[:3]}")
    for sid in (PRIMARY, LAYOUT):
        d = os.path.join(data_root, "samples", DATASET_ID, sid)
        on_disk = {f"samples/{DATASET_ID}/{sid}/{n}" for n in os.listdir(d)}
        stray = on_disk - expected_paths
        if stray:
            errors.append(f"{len(stray)} stray sample files in {sid}")
    frac = above255 / max(total, 1)
    if frac < MIN_GLOBAL_FRACTION_ABOVE_255:
        errors.append(f"only {frac:.3f} of values exceed 255: uint16 width would be hollow")
    summary = summarize(index)
    manifest = tomllib.loads(open(manifest_path, encoding="utf-8").read())
    for s in manifest["series"]:
        got = summary.get(s["id"])
        if got is None:
            errors.append(f"manifest series {s['id']} not built")
            continue
        if s["sample_count"] != got["sample_count"] or s["total_size_bytes"] != got["total_size_bytes"]:
            errors.append(f"manifest totals for {s['id']} ({s['sample_count']}, {s['total_size_bytes']}) "
                          f"!= realized ({got['sample_count']}, {got['total_size_bytes']})")
    p = summary[PRIMARY]
    if p["value_count"] < 10000 or p["median_values"] < 1000:
        errors.append(f"primary below floor: {p}")
    print(json.dumps({"summary": summary, "fraction_above_255": round(frac, 4),
                      "errors": len(errors)}, indent=2, sort_keys=True))
    if errors:
        for e in errors[:50]:
            print("ERROR", e)
        raise SystemExit(f"verify failed with {len(errors)} errors")
    print("verify ok")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["build", "verify"])
    ap.add_argument("--data-root", required=True)
    ap.add_argument("--sources", required=True)
    ap.add_argument("--manifest")
    a = ap.parse_args()
    if a.cmd == "build":
        build(a.data_root, a.sources)
    else:
        verify(a.data_root, a.sources, a.manifest)


if __name__ == "__main__":
    main()
