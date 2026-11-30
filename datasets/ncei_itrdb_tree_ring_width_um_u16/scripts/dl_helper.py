#!/usr/bin/env python3
"""Offline bookkeeping for download.sh (no network I/O happens here).

  plan   SOURCES RWL_DIR CFG        write a curl -K config for pending files
  settle SOURCES RWL_DIR WRITEOUT   promote .part files curl fetched successfully
  final  SOURCES RWL_DIR OUT_TSV MAX_DRIFT
                                    check every pinned file and write a
                                    manifest with actual size and SHA-256

A file is pending when it is missing or its size differs from the pinned
size (and it is not a recorded upstream revision). A .part file is promoted
only when curl reported exit code 0 and HTTP 200, the payload is plain text
(no NUL byte, not an HTML page) and it contains at least one Tucson-style
numeric data line (LF, CRLF and bare-CR line endings all accepted). When curl succeeded but the size differs from the pin,
the upstream file was revised after the pin; it is kept, recorded in
size_drift.tsv, and the run fails if more than MAX_DRIFT files drifted.
"""

import csv
import hashlib
import os
import re
import sys

DATA_LINE_RE = re.compile(rb"^[^\r\n]{6,9}-?\d{1,4}(?: {1,5}-?\d{1,6}){3}", re.M)


def read_sources(path):
    with open(path, newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh, delimiter="\t"))
    # The first five columns drive the download; later columns (pinned study
    # metadata from discover.sh) are used by the build only.
    if not rows or list(rows[0])[:5] != ["region", "filename", "size_bytes", "last_modified", "url"]:
        raise SystemExit("sources.tsv: unexpected header or empty")
    return rows


def target_path(rwl_dir, row):
    return os.path.join(rwl_dir, row["region"], row["filename"])


def drift_path(rwl_dir):
    return os.path.join(rwl_dir, "..", "size_drift.tsv")


def read_drift(rwl_dir):
    out = {}
    p = drift_path(rwl_dir)
    if os.path.exists(p):
        for line in open(p, encoding="utf-8"):
            parts = line.rstrip("\n").split("\t")
            if len(parts) == 3 and parts[0] != "relpath":
                out[parts[0]] = (int(parts[1]), int(parts[2]))
    return out


def relpath(row):
    return f"{row['region']}/{row['filename']}"


def is_done(rwl_dir, row, drift):
    t = target_path(rwl_dir, row)
    if not os.path.exists(t):
        return False
    size = os.path.getsize(t)
    if size == int(row["size_bytes"]):
        return True
    d = drift.get(relpath(row))
    return d is not None and d[1] == size


def semantic_problem(path):
    with open(path, "rb") as fh:
        data = fh.read()
    if not data:
        return "empty payload"
    if b"\x00" in data:
        return "binary payload (NUL byte)"
    head = data.lstrip()[:64].lower()
    if head.startswith(b"<!doctype") or head.startswith(b"<html") or head.startswith(b"<?xml"):
        return "HTML/XML page instead of a Tucson text file"
    # Some files (e.g. the Schweingruber collection) use bare CR (old Mac)
    # line endings; normalise before the line-anchored check, as the parser does.
    if not DATA_LINE_RE.search(data.replace(b"\r\n", b"\n").replace(b"\r", b"\n")):
        return "no Tucson decadal data line"
    return None


def cmd_plan(sources, rwl_dir, cfg):
    rows = read_sources(sources)
    drift = read_drift(rwl_dir)
    pending = 0
    with open(cfg, "w", encoding="utf-8") as fh:
        for row in rows:
            if is_done(rwl_dir, row, drift):
                continue
            t = target_path(rwl_dir, row)
            os.makedirs(os.path.dirname(t), exist_ok=True)
            if os.path.exists(t + ".part"):
                os.remove(t + ".part")
            fh.write(f'url = "{row["url"]}"\noutput = "{t}.part"\n')
            pending += 1
    print(pending)


def cmd_settle(sources, rwl_dir, writeout):
    rows = {target_path(rwl_dir, r) + ".part": r for r in read_sources(sources)}
    drift = read_drift(rwl_dir)
    promoted = failed = drifted = 0
    seen = set()
    for line in open(writeout, encoding="utf-8", errors="replace"):
        parts = line.rstrip("\n").split("\t")
        if len(parts) != 4:
            continue
        code, http, _size, part = parts
        if part not in rows or part in seen:
            continue
        seen.add(part)
        row = rows[part]
        if code != "0" or http != "200" or not os.path.exists(part):
            print(f"transfer_failed exit={code} http={http} file={relpath(row)}")
            if os.path.exists(part):
                os.remove(part)
            failed += 1
            continue
        problem = semantic_problem(part)
        if problem:
            print(f"invalid_payload file={relpath(row)} reason={problem}")
            os.remove(part)
            failed += 1
            continue
        size = os.path.getsize(part)
        if size != int(row["size_bytes"]):
            drift[relpath(row)] = (int(row["size_bytes"]), size)
            print(f"size_drift file={relpath(row)} pinned={row['size_bytes']} actual={size}")
            drifted += 1
        os.replace(part, part[:-5])
        promoted += 1
    with open(drift_path(rwl_dir), "w", encoding="utf-8") as fh:
        fh.write("relpath\tpinned_size\tactual_size\n")
        for k in sorted(drift):
            fh.write(f"{k}\t{drift[k][0]}\t{drift[k][1]}\n")
    print(f"settle promoted={promoted} failed={failed} drifted={drifted}")


def cmd_final(sources, rwl_dir, out_tsv, max_drift):
    rows = read_sources(sources)
    drift = read_drift(rwl_dir)
    missing = [relpath(r) for r in rows if not is_done(rwl_dir, r, drift)]
    if missing:
        raise SystemExit(f"{len(missing)} pinned files missing or wrong size, e.g. {missing[:5]}")
    if len(drift) > max_drift:
        raise SystemExit(f"{len(drift)} files changed upstream since the pin (> {max_drift}); re-run discover.sh")
    total = 0
    bad = []
    with open(out_tsv, "w", encoding="utf-8") as fh:
        fh.write("region\tfilename\tsize_bytes\tsha256\tsize_drift\n")
        for r in rows:
            t = target_path(rwl_dir, r)
            problem = semantic_problem(t)
            if problem:
                bad.append(f"{relpath(r)}: {problem}")
            h = hashlib.sha256(open(t, "rb").read()).hexdigest()
            size = os.path.getsize(t)
            total += size
            fh.write(f"{r['region']}\t{r['filename']}\t{size}\t{h}\t{int(relpath(r) in drift)}\n")
    if bad:
        raise SystemExit(f"{len(bad)} invalid payloads, e.g. {bad[:5]}")
    print(f"final files={len(rows)} bytes={total} drifted={len(drift)}")


def main():
    cmd = sys.argv[1]
    if cmd == "plan":
        cmd_plan(*sys.argv[2:5])
    elif cmd == "settle":
        cmd_settle(*sys.argv[2:5])
    elif cmd == "final":
        cmd_final(sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]))
    else:
        raise SystemExit(f"unknown command {cmd}")


if __name__ == "__main__":
    main()
