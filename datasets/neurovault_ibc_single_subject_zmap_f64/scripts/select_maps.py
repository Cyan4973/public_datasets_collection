#!/usr/bin/env python3
"""Deterministic selection of NeuroVault collection 6618 per-session Z maps.

Input: the paged API JSON listing of collection 6618 (all pages).
Output: selection.tsv with one row per selected image.

Rules (documented in README.md):
  * keep only map_type == 'Z map', analysis_level == 'single-subject',
    collection_id == 6618, data_origin == 'volume', is_thresholded false;
  * keep only per-session maps (name token dir-ap or dir-pa); the 'ffx'
    fixed-effects maps pooled across sessions are a different estimation
    stage and are excluded;
  * for each task (sorted), take PICKS_PER_TASK maps from distinct subjects
    (round-robin over a global subject counter) and distinct canonical
    contrasts (quantile stride over the sorted canonical contrast list; the
    canonical key drops run-NN_ tokens and identifies sign-reversed a-b/b-a
    pairs); within the chosen (subject, task, canonical contrast) bucket take
    the lowest API id, so session/run repeats and sign flips of the same
    contrast are never both selected.
"""
import glob
import json
import re
import sys

PICKS_PER_TASK = 2
RUN_RE = re.compile(r"^run-\d+_")
NAME_RE = re.compile(r"^(sub-\d+)_(ses-\d+)_task-(.+?)_(dir-ap|dir-pa|ffx)_(.+)$")


def contrast_key(contrast):
    """Canonical contrast identity: drop a leading run-NN_ token and treat a
    sign-reversed 'a-b' / 'b-a' pair as the same contrast."""
    c = RUN_RE.sub("", contrast)
    parts = c.split("-")
    if len(parts) == 2:
        return "-".join(sorted(parts))
    return c


def main(pages_glob, out_path):
    rows = []
    for path in sorted(glob.glob(pages_glob)):
        with open(path, encoding="utf-8") as fh:
            rows.extend(json.load(fh)["results"])
    ids = [r["id"] for r in rows]
    if len(ids) != len(set(ids)):
        raise SystemExit("duplicate API ids in listing")
    if len(rows) != 9532:
        raise SystemExit(f"expected 9532 images in collection 6618, got {len(rows)}")
    buckets = {}
    for r in rows:
        if (r["map_type"], r["analysis_level"], r["collection_id"], r["data_origin"], r["is_thresholded"]) != (
            "Z map", "single-subject", 6618, "volume", False):
            continue
        m = NAME_RE.match(r["name"])
        if not m:
            continue
        sub, ses, task, kind, contrast = m.groups()
        if kind == "ffx":
            continue
        if task != r["task"] or sub != r["subject_id"]:
            raise SystemExit(f"name/metadata mismatch for {r['id']} {r['name']}")
        buckets.setdefault(task, {}).setdefault(sub, {}).setdefault(contrast_key(contrast), []).append(r)
    out = []
    k = 0
    for task in sorted(buckets):
        subjects = sorted(buckets[task])
        used_contrasts = set()
        used_subjects = set()
        for j in range(PICKS_PER_TASK):
            # next subject in global round-robin not yet used for this task
            for _ in range(len(subjects)):
                sub = subjects[k % len(subjects)]
                k += 1
                if sub not in used_subjects:
                    break
            used_subjects.add(sub)
            contrasts = sorted(buckets[task][sub])
            start = (len(contrasts) * (2 * j + 1)) // (2 * PICKS_PER_TASK)
            chosen = None
            for off in range(len(contrasts)):
                c = contrasts[(start + off) % len(contrasts)]
                if c not in used_contrasts:
                    chosen = c
                    break
            if chosen is None:
                raise SystemExit(f"no distinct contrast left for {task} {sub}")
            used_contrasts.add(chosen)
            r = min(buckets[task][sub][chosen], key=lambda x: x["id"])
            url = r["file"].replace("http://", "https://", 1)
            contrast = NAME_RE.match(r["name"]).group(5)
            out.append((r["id"], r["name"], sub, task, contrast, r["file_size"], url))
    out.sort()
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write("api_id\tname\tsubject\ttask\tcontrast\tfile_size\turl\n")
        for row in out:
            fh.write("\t".join(str(x) for x in row) + "\n")
    print(f"selected {len(out)} maps, {sum(r[5] for r in out)} gz bytes, "
          f"{len({r[2] for r in out})} subjects, {len({r[3] for r in out})} tasks")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
