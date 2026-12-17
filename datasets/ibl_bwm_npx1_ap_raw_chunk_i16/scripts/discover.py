#!/usr/bin/env python3
"""Resolve the pinned insertion list (sources.tsv) for ibl_bwm_npx1_ap_raw_chunk_i16.

Network I/O goes through the curl CLI (so the user's curl proxy configuration
applies); Python only parses what curl returns. This script documents how the
recipe's sources.tsv was produced; download.sh never runs it.

Deterministic selection rule
----------------------------
* Labs: the common prefixes under ``data/`` of the public bucket, sorted,
  excluding the non-lab prefixes ``registration/`` and ``resources/``.
* Within a lab, subjects in ascending lexicographic order.
* Within a subject, every key under ``data/<lab>/Subjects/<subject>/`` is
  listed with ``delimiter=/raw_ephys_data/`` so each session with raw ephys
  data collapses to one common prefix. Sessions are visited newest date first
  (then ascending session number); only ``raw_ephys_data/probe00/`` is
  considered (one insertion per subject, at most).
* An insertion qualifies when probe00 holds exactly one ``*.ap.cbin``, one
  ``*.ap.ch`` and one ``*.ap.meta``, and both small files pass the gates in
  ``ibl_ap.py`` (Neuropixels 1.0 ``imDatPrb_type=0``, 385 saved channels,
  ``snsApLfSy=384,0,1``, 30 kHz, AP gain 500 on all 384 imroTbl rows; mtscomp
  zlib, int16, time-diff only, chunk order F, 1-s chunks around the middle).
* The first qualifying session of a subject is taken; a lab stops after
  ``--per-lab`` picks (default 2; at most 200 subjects tried per lab). The
  chunk index is ``n_chunks // 2``. Run 2026-12-16: 22 insertions.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ibl_ap  # noqa: E402

BUCKET = "https://ibl-brain-wide-map-public.s3.amazonaws.com"
NS = "{http://s3.amazonaws.com/doc/2006-03-01/}"
SKIP_PREFIXES = {"data/registration/", "data/resources/"}


def curl_bytes(url: str) -> bytes:
    out = subprocess.run(
        ["curl", "--globoff", "--fail", "--silent", "--show-error", "--location",
         "--retry", "5", "--retry-delay", "2", "--max-time", "120", url],
        check=True, stdout=subprocess.PIPE)
    return out.stdout


def list_objects(prefix: str, delimiter: str | None):
    """Yield ('key', key, size) and ('prefix', prefix, 0) for one S3 listing."""
    token = None
    while True:
        params = {"list-type": "2", "prefix": prefix, "max-keys": "1000"}
        if delimiter:
            params["delimiter"] = delimiter
        if token:
            params["continuation-token"] = token
        root = ET.fromstring(curl_bytes(BUCKET + "/?" + urllib.parse.urlencode(params)))
        for c in root.findall(NS + "Contents"):
            yield "key", c.find(NS + "Key").text, int(c.find(NS + "Size").text)
        for p in root.findall(NS + "CommonPrefixes"):
            yield "prefix", p.find(NS + "Prefix").text, 0
        if root.findtext(NS + "IsTruncated") == "true":
            token = root.findtext(NS + "NextContinuationToken")
        else:
            return


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--per-lab", type=int, default=2)
    ap.add_argument("--max-subjects-per-lab", type=int, default=200)
    ap.add_argument("--out", required=True)
    ap.add_argument("--log", required=True)
    args = ap.parse_args()

    log = open(args.log, "w")

    def say(msg: str) -> None:
        print(msg, flush=True)
        log.write(msg + "\n")
        log.flush()

    labs = sorted(p for kind, p, _ in list_objects("data/", "/")
                  if kind == "prefix" and p not in SKIP_PREFIXES)
    say(f"labs={labs}")
    rows = []
    for lab_prefix in labs:
        lab = lab_prefix.split("/")[1]
        subjects = sorted(p for kind, p, _ in list_objects(lab_prefix + "Subjects/", "/")
                          if kind == "prefix")
        picks = 0
        for subj_prefix in subjects[: args.max_subjects_per_lab]:
            if picks >= args.per_lab:
                break
            subject = subj_prefix.split("/")[3]
            sessions = sorted(
                (p for kind, p, _ in list_objects(subj_prefix, "/raw_ephys_data/")
                 if kind == "prefix"),
                key=lambda p: (tuple(-ord(ch) for ch in p.split("/")[4]), p.split("/")[5]))
            for sess in sessions:
                probe_prefix = sess + "probe00/_spikeglx_ephysData"
                keys = {k: s for kind, k, s in list_objects(probe_prefix, None) if kind == "key"}
                cb = [k for k in keys if k.endswith(".cbin") and ".ap." in k]
                ch = [k for k in keys if k.endswith(".ch") and ".ap." in k]
                me = [k for k in keys if k.endswith(".meta") and ".ap." in k]
                if not (len(cb) == len(ch) == len(me) == 1):
                    say(f"skip {sess} probe00 ap files cbin={len(cb)} ch={len(ch)} meta={len(me)}")
                    continue
                meta_bytes = curl_bytes(BUCKET + "/" + me[0])
                ch_bytes = curl_bytes(BUCKET + "/" + ch[0])
                try:
                    meta = ibl_ap.check_meta(meta_bytes)
                    plan = ibl_ap.check_ch(json.loads(ch_bytes), keys[cb[0]], meta)
                except ibl_ap.GateError as exc:
                    say(f"reject {sess} probe00: {exc}")
                    continue
                parts = sess.split("/")
                row = {
                    "lab": lab, "subject": subject, "date": parts[4], "number": parts[5],
                    "probe": "probe00",
                    "cbin_key": cb[0], "cbin_size": keys[cb[0]],
                    "ch_key": ch[0], "ch_size": len(ch_bytes),
                    "ch_sha256": hashlib.sha256(ch_bytes).hexdigest(),
                    "meta_key": me[0], "meta_size": len(meta_bytes),
                    "meta_sha256": hashlib.sha256(meta_bytes).hexdigest(),
                    "sha1_compressed": plan["sha1_compressed"],
                    "n_chunks": plan["n_chunks"], "chunk_index": plan["chunk_index"],
                    "byte_start": plan["byte_start"], "byte_end": plan["byte_end"],
                    "sample_start": plan["sample_start"], "sample_end": plan["sample_end"],
                    "probe_pn": meta["imDatPrb_pn"], "probe_sn": meta["imDatPrb_sn"],
                }
                if keys[ch[0]] != len(ch_bytes) or keys[me[0]] != len(meta_bytes):
                    raise SystemExit(f"listing size mismatch for {sess}")
                rows.append(row)
                picks += 1
                say(f"pick {lab} {subject} {parts[4]}/{parts[5]} chunk={plan['chunk_index']}/"
                    f"{plan['n_chunks']} bytes={plan['byte_end'] - plan['byte_start']}")
                break
            else:
                say(f"no qualifying insertion for {lab}/{subject}")
        say(f"lab {lab}: picks={picks}")

    cols = list(ibl_ap.SOURCE_COLUMNS)
    with open(args.out, "w") as f:
        f.write("\t".join(cols) + "\n")
        for r in rows:
            f.write("\t".join(str(r[c]) for c in cols) + "\n")
    total = sum(r["byte_end"] - r["byte_start"] + r["ch_size"] + r["meta_size"] for r in rows)
    say(f"insertions={len(rows)} expected_download_bytes={total}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
