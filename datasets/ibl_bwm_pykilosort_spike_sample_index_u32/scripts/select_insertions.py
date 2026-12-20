#!/usr/bin/env python3
"""Select the pinned IBL Brain-Wide Map probe insertions from saved S3 listing pages.

Input: ListObjectsV2 XML pages (no delimiter) under data/<lab>/Subjects/ for
the 12 IBL labs, as written by discover.sh. Output: sources.tsv with one row
per selected insertion (spikes.samples, pykilosort log and SpikeGLX .ap.meta:
key / size / ETag each) plus a discovery report with the size distribution.

Generation process: only IBL's 2024 full-dataset spike-sorting re-run
(pykilosort 1.7.0), which the bucket stores in the revision folder
alf/probeNN/pykilosort/#2024-05-06#/. The unrevisioned alf/probeNN/pykilosort/
files (earlier mixed pykilosort builds), every other revision folder
(#2024-03-22#, #2022-08-04#) and the top-level alf/probeNN/spikes.samples
files are never selected.

Eligibility of an insertion data/<lab>/Subjects/<subject>/<date>/<nnn>/alf/probeNN/:
  * exactly one alf/probeNN/pykilosort/#2024-05-06#/spikes.samples.<uuid>.npy,
  * exactly one alf/probeNN/pykilosort/#2024-05-06#/_ibl_log.info_pykilosort.<uuid>.log
    whose head contains 'Starting Pykilosort version 1.7.0',
  * exactly one raw_ephys_data/probeNN/_spikeglx_ephysData_g*_t*.imec*.ap.<uuid>.meta
    (no '#'), passing the Neuropixels 1.0 / 30 kHz gate of scripts/ibl_spikes.py,
  * spikes.samples object size within [MIN_BYTES, MAX_BYTES] (see README:
    the primary-output cap forces the low tail of the size distribution),
  * subject not one of the two DANDI:000409 subjects already used by the
    accepted recipe dandi_ibl_bwm_spike_amplitudes_f64 (CSH_ZAD_001, DY_008).

Selection: one insertion per subject (its smallest eligible insertion, ties
broken by key order). Coverage first, then size: the smallest-insertion
subject of every lab with an eligible subject is taken, and the remaining
TOTAL - n_labs slots go to the globally smallest remaining subjects (ties by
lab, then name). Rows are written grouped by lab, in key order. The 2024 re-run's
spike vectors are large (median ~28 M spikes); with >= 24 insertions under
the 1 GB primary cap this smallest-first rule is required, and the selection
fails if the uint32 output would exceed MAX_U32_OUTPUT.
"""
from __future__ import annotations

import argparse
import html
import importlib.util
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

LABS = [
    "angelakilab", "churchlandlab", "churchlandlab_ucla", "cortexlab", "danlab",
    "hausserlab", "hoferlab", "mainenlab", "mrsicflogellab", "steinmetzlab",
    "wittenlab", "zadorlab",
]
EXCLUDED_SUBJECTS = {"CSH_ZAD_001", "DY_008"}
REVISION = "#2024-05-06#"
SORTER_MARK = "Starting Pykilosort version 1.7.0"
TOTAL = 24
MIN_BYTES = 30_000_000
MAX_BYTES = 115_000_000
MAX_U32_OUTPUT = 990_000_000
UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
SESSION_RE = re.compile(r"^data/([^/]+)/Subjects/([^/]+)/(\d{4}-\d{2}-\d{2})/(\d{3})/(.*)$")
SAMPLES_RE = re.compile(rf"^alf/(probe0\d)/pykilosort/{re.escape(REVISION)}/spikes\.samples\.{UUID}\.npy$")
LOG_RE = re.compile(rf"^alf/(probe0\d)/pykilosort/{re.escape(REVISION)}/_ibl_log\.info_pykilosort\.{UUID}\.log$")
META_RE = re.compile(rf"^raw_ephys_data/(probe0\d)/_spikeglx_ephysData_g\d+_t\d+\.imec\d?\.ap\.{UUID}\.meta$")
ANY_REV_SAMPLES_RE = re.compile(r"^alf/probe0\d/pykilosort/(#[^/]+#)/spikes\.samples\.")
CONTENTS_RE = re.compile(r"<Contents>(.*?)</Contents>", re.S)


def field(block: str, name: str) -> str:
    m = re.search(rf"<{name}>([^<]*)</{name}>", block)
    if not m:
        raise SystemExit(f"listing entry without <{name}>: {block[:200]}")
    return html.unescape(m.group(1))


def pct_rank(sorted_vals: list[int], x: float) -> float:
    return 100.0 * sum(1 for v in sorted_vals if v < x) / len(sorted_vals)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--total", type=int, default=TOTAL)
    ap.add_argument("--emit-keys", help="write the .ap.meta and log keys of size-eligible insertions and stop")
    ap.add_argument("--meta-dir", help="directory holding fetched metas at <dir>/<key>")
    ap.add_argument("--log-dir", help="directory holding fetched log heads at <dir>/<key>")
    args = ap.parse_args()
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("ibl_spikes", Path(__file__).with_name("ibl_spikes.py"))
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)

    samples: dict[tuple, list] = defaultdict(list)
    logs: dict[tuple, list] = defaultdict(list)
    metas: dict[tuple, list] = defaultdict(list)
    n_keys = n_unrev = n_toplevel = 0
    rev_counts: Counter = Counter()
    for page in sorted(Path(args.pages).glob("*.xml")):
        text = page.read_text(encoding="utf-8")
        if "<ListBucketResult" not in text:
            raise SystemExit(f"not a listing page: {page}")
        for block in CONTENTS_RE.findall(text):
            n_keys += 1
            key = field(block, "Key")
            m = SESSION_RE.match(key)
            if not m:
                continue
            lab, subject, date, num, rest = m.groups()
            mr = ANY_REV_SAMPLES_RE.match(rest)
            if mr:
                rev_counts[mr.group(1)] += 1
            if re.match(rf"^alf/probe0\d/pykilosort/spikes\.samples\.{UUID}\.npy$", rest):
                n_unrev += 1
            if re.match(r"^alf/probe0\d/spikes\.samples\.", rest):
                n_toplevel += 1
            entry = (key, int(field(block, "Size")), field(block, "ETag").strip('"'), field(block, "LastModified"))
            for regex, store in ((SAMPLES_RE, samples), (LOG_RE, logs), (META_RE, metas)):
                mm = regex.match(rest)
                if mm:
                    store[(lab, subject, date, num, mm.group(1))].append(entry)
                    break

    report = [
        f"listed keys: {n_keys}",
        f"spikes.samples keys per revision folder: {dict(sorted(rev_counts.items()))}",
        f"unrevisioned alf/probeNN/pykilosort/spikes.samples keys (earlier mixed pykilosort builds, ignored): {n_unrev}",
        f"top-level alf/probeNN/spikes.samples keys (older sorter output, ignored): {n_toplevel}",
        f"{REVISION} spikes.samples insertions: {len(samples)}",
    ]
    complete = [ins for ins in sorted(samples)
                if len(samples[ins]) == 1 and len(logs.get(ins, [])) == 1 and len(metas.get(ins, [])) == 1]
    report.append(f"... with exactly one samples file, one {REVISION} pykilosort log and one ap.meta: {len(complete)}")
    sizes = sorted(samples[ins][0][1] for ins in complete)
    qs = [0, 5, 10, 25, 50, 75, 90, 95, 100]
    report.append("size distribution of those spikes.samples files (bytes, uint64): " + ", ".join(
        f"p{q}={sizes[min(len(sizes) - 1, int(q / 100 * len(sizes)))]}" for q in qs))
    report.append(f"size window [{MIN_BYTES},{MAX_BYTES}] = percentile {pct_rank(sizes, MIN_BYTES):.1f} to "
                  f"{pct_rank(sizes, MAX_BYTES + 1):.1f} of that distribution")

    eligible: dict[str, dict[str, tuple]] = defaultdict(dict)
    n_size = n_gate_fail = n_log_fail = 0
    fetch_keys = []
    for ins in complete:
        lab, subject, date, num, probe = ins
        size = samples[ins][0][1]
        if not (MIN_BYTES <= size <= MAX_BYTES):
            continue
        n_size += 1
        if subject in EXCLUDED_SUBJECTS:
            continue
        mkey, lkey = metas[ins][0][0], logs[ins][0][0]
        fetch_keys += [mkey, lkey]
        if args.emit_keys:
            continue
        if not (args.meta_dir and args.log_dir):
            raise SystemExit("--meta-dir and --log-dir are required for the final selection")
        mblob = (Path(args.meta_dir) / mkey).read_bytes()
        if len(mblob) != metas[ins][0][1]:
            raise SystemExit(f"fetched meta size mismatch: {mkey}")
        reasons, _ = tool.meta_gate(tool.parse_meta(mblob.decode("latin1")))
        if reasons:
            n_gate_fail += 1
            report.append(f"meta gate fail {lab}/{subject}/{date}/{num}/{probe}: {'; '.join(reasons)}")
            continue
        lhead = (Path(args.log_dir) / lkey).read_bytes().decode("utf-8", "replace")
        if SORTER_MARK not in lhead:
            n_log_fail += 1
            report.append(f"sorter-version fail {lab}/{subject}/{date}/{num}/{probe}")
            continue
        cur = eligible[lab].get(subject)
        if cur is None or size < cur[1][1]:  # smallest eligible insertion of the subject
            eligible[lab][subject] = (ins, samples[ins][0], logs[ins][0], metas[ins][0])
    report.append(f"... of which samples size in window: {n_size}")
    if args.emit_keys:
        Path(args.emit_keys).write_text("\n".join(fetch_keys) + "\n", encoding="utf-8")
        print(f"wrote {len(fetch_keys)} keys")
        return 0
    report.append(f"... failing the NP1.0/30 kHz meta gate: {n_gate_fail}; failing the sorter-version gate: {n_log_fail}")

    unknown = sorted(set(eligible) - set(LABS))
    if unknown:
        raise SystemExit(f"unexpected labs: {unknown}")
    # coverage first, then size: round 1 takes the smallest subject of every lab,
    # the remaining slots go to the globally smallest remaining subjects.
    ranked = {lab: sorted(eligible.get(lab, {}), key=lambda s, lab=lab: (eligible[lab][s][1][1], s))
              for lab in LABS}
    picks = [(lab, ranked[lab][0]) for lab in LABS if ranked[lab]][:args.total]
    rest = sorted(((eligible[lab][s][1][1], lab, s) for lab in LABS for s in ranked[lab][1:]))
    picks += [(lab, s) for _, lab, s in rest[:args.total - len(picks)]]
    order = {lab: i for i, lab in enumerate(LABS)}
    picks.sort(key=lambda p: (order[p[0]], eligible[p[0]][p[1]][0]))
    rows = [eligible[lab][s] for lab, s in picks]
    for lab in LABS:
        report.append(f"{lab}: eligible_subjects={len(ranked[lab])} picked={sum(1 for p in picks if p[0] == lab)}")
    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("order\tlab\tsubject\tdate\tnumber\tprobe\tkey\tsize_bytes\tetag\tlast_modified"
                 "\tlog_key\tlog_size\tlog_etag\tmeta_key\tmeta_size\tmeta_etag\n")
        for i, ((lab, subj, date, num, probe), s, lg, mt) in enumerate(rows, 1):
            fh.write(f"{i}\t{lab}\t{subj}\t{date}\t{num}\t{probe}\t{s[0]}\t{s[1]}\t{s[2]}\t{s[3]}"
                     f"\t{lg[0]}\t{lg[1]}\t{lg[2]}\t{mt[0]}\t{mt[1]}\t{mt[2]}\n")
    npy_bytes = sum(r[1][1] for r in rows)
    total_bytes = sum(r[1][1] + r[2][1] + r[3][1] for r in rows)
    approx_u32 = (npy_bytes - 128 * len(rows)) // 2
    report.append(f"selected insertions: {len(rows)} labs: {len({r[0][0] for r in rows})} "
                  f"npy_bytes: {npy_bytes} download_bytes: {total_bytes} approx_u32_output: {approx_u32}")
    sel = sorted(r[1][1] for r in rows)
    report.append(f"selected npy sizes: min={sel[0]} median={sel[len(sel) // 2]} max={sel[-1]} = percentile "
                  f"{pct_rank(sizes, sel[0]):.1f}/{pct_rank(sizes, sel[len(sel) // 2]):.1f}/"
                  f"{pct_rank(sizes, sel[-1]):.1f} of the eligible {REVISION} distribution")
    if approx_u32 > MAX_U32_OUTPUT:
        raise SystemExit(f"selection would emit {approx_u32} bytes > {MAX_U32_OUTPUT}")
    Path(args.report).write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
