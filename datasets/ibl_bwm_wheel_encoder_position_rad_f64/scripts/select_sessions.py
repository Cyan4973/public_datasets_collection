#!/usr/bin/env python3
"""Select the pinned IBL Brain-Wide Map sessions from saved S3 listing pages.

Input: ListObjectsV2 XML pages (no delimiter) under data/<lab>/Subjects/ for
the 12 IBL labs, as written by discover.sh. Output: sources.tsv with one row
per selected session (key, size, ETag) plus a discovery report.

Eligibility of a session folder data/<lab>/Subjects/<subject>/<date>/<nnn>/:
  * exactly one top-level alf/_ibl_wheel.position.<uuid>.npy (the default
    revision; files inside alf/#YYYY-MM-DD#/ revision folders are ignored and
    never selected),
  * at least one object under the top-level alf/probe00/ folder (a Neuropixels
    ephys session of the Brain-Wide Map, FPGA-synchronised),
  * subject not one of the two DANDI:000409 subjects already used by the
    accepted recipe dandi_ibl_bwm_spike_amplitudes_f64 (CSH_ZAD_001, DY_008);
    all their sessions are excluded.

Selection: one session per subject (its first eligible session in key order,
i.e. earliest date then lowest session number), so no two samples share a
subject or are revisions of one another. Within each lab the eligible
subjects are sorted by name; the lab quota is filled with evenly spaced
subjects (index floor((j + 0.5) * n / quota)). Lab quotas: TOTAL sessions
distributed as evenly as possible over the 12 labs, capped by each lab's
eligible subject count, leftovers redistributed round-robin in lab order.
"""
from __future__ import annotations

import argparse
import html
import re
import sys
from collections import defaultdict
from pathlib import Path

LABS = [
    "angelakilab", "churchlandlab", "churchlandlab_ucla", "cortexlab", "danlab",
    "hausserlab", "hoferlab", "mainenlab", "mrsicflogellab", "steinmetzlab",
    "wittenlab", "zadorlab",
]
EXCLUDED_SUBJECTS = {"CSH_ZAD_001", "DY_008"}
TOTAL = 84
SESSION_RE = re.compile(r"^data/([^/]+)/Subjects/([^/]+)/(\d{4}-\d{2}-\d{2})/(\d{3})/(.*)$")
WHEEL_RE = re.compile(
    r"^alf/_ibl_wheel\.position\.[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\.npy$"
)
CONTENT_RE = re.compile(
    r"<Contents><Key>([^<]*)</Key><LastModified>([^<]*)</LastModified><ETag>([^<]*)</ETag><Size>(\d+)</Size>"
)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--report", required=True)
    ap.add_argument("--total", type=int, default=TOTAL)
    args = ap.parse_args()

    wheel: dict[tuple, list] = defaultdict(list)
    probe00: set[tuple] = set()
    revision_wheel: dict[tuple, int] = defaultdict(int)
    nkeys = 0
    for page in sorted(Path(args.pages).glob("*.xml")):
        text = page.read_text(encoding="utf-8")
        if "<ListBucketResult" not in text:
            raise SystemExit(f"not a listing page: {page}")
        for key, modified, etag, size in CONTENT_RE.findall(text):
            nkeys += 1
            key = html.unescape(key)
            m = SESSION_RE.match(key)
            if not m:
                continue
            lab, subject, date, num, rest = m.groups()
            sess = (lab, subject, date, num)
            if rest.startswith("alf/probe00/"):
                probe00.add(sess)
            if WHEEL_RE.match(rest):
                wheel[sess].append((key, int(size), html.unescape(etag).strip('"'), modified))
            elif rest.startswith("alf/#") and "/_ibl_wheel.position." in rest:
                revision_wheel[sess] += 1

    report = [f"listed keys: {nkeys}", f"sessions with top-level wheel.position: {len(wheel)}",
              f"sessions with alf/probe00/: {len(probe00)}",
              f"sessions with revision-folder wheel.position (ignored): {len(revision_wheel)}"]
    eligible: dict[str, dict[str, tuple]] = defaultdict(dict)
    n_eligible_sessions = 0
    for sess in sorted(wheel):
        lab, subject, date, num = sess
        if sess not in probe00 or len(wheel[sess]) != 1:
            continue
        n_eligible_sessions += 1
        if subject in EXCLUDED_SUBJECTS:
            continue
        if subject not in eligible[lab]:
            eligible[lab][subject] = (sess, wheel[sess][0])
    report.append(f"eligible ephys sessions (probe00 + one top-level wheel file): {n_eligible_sessions}")

    counts = {lab: len(eligible.get(lab, {})) for lab in LABS}
    unknown = sorted(set(eligible) - set(LABS))
    if unknown:
        raise SystemExit(f"unexpected labs: {unknown}")
    quota = {lab: 0 for lab in LABS}
    remaining = args.total
    while remaining > 0:
        progressed = False
        for lab in LABS:
            if remaining and quota[lab] < counts[lab]:
                quota[lab] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            break

    rows = []
    for lab in LABS:
        subjects = sorted(eligible.get(lab, {}))
        n, q = len(subjects), quota[lab]
        picks = [subjects[int((j + 0.5) * n / q)] for j in range(q)] if q else []
        assert len(set(picks)) == q
        report.append(f"{lab}: eligible_subjects={n} quota={q}")
        for subject in picks:
            (lab_, subj, date, num), (key, size, etag, modified) = eligible[lab][subject]
            rows.append((lab, subj, date, num, key, size, etag, modified))

    with open(args.out, "w", encoding="utf-8") as fh:
        fh.write("order\tlab\tsubject\tdate\tnumber\tkey\tsize_bytes\tetag\tlast_modified\n")
        for i, (lab, subj, date, num, key, size, etag, modified) in enumerate(rows, 1):
            fh.write(f"{i}\t{lab}\t{subj}\t{date}\t{num}\t{key}\t{size}\t{etag}\t{modified}\n")
    total_bytes = sum(r[5] for r in rows)
    report.append(f"selected sessions: {len(rows)} total_bytes: {total_bytes}")
    Path(args.report).write_text("\n".join(report) + "\n", encoding="utf-8")
    print("\n".join(report))
    return 0


if __name__ == "__main__":
    sys.exit(main())
