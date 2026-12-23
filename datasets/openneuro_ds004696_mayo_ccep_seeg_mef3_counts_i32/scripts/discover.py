#!/usr/bin/env python3
"""Helpers for discover.sh: parse S3 listings, apply the deterministic channel
selection rule, and pin object versions. No network I/O (curl does that)."""
import argparse
import csv
import os
import re
import sys
import urllib.parse
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mef3_red as mef  # noqa: E402

SUBJECTS = ["01", "02", "03", "04", "05", "06", "07", "08"]
PER_SUBJECT = 3
EXPECTED_UCF = 0.2658386864277569  # microvolts per count, every channel
EXPECTED_FS = 2048.0
INT16_MAX = 32767
PREFIX = "ds004696"


def run_base(s):
    return f"{PREFIX}/sub-{s}/ses-ieeg01/ieeg/sub-{s}_ses-ieeg01_task-ccep_run-01"


def channel_key(s, ch, ext):
    return f"{run_base(s)}_ieeg.mefd/{ch}.timd/{ch}-000000.segd/{ch}-000000.{ext}"


def channels_key(s):
    return f"{run_base(s)}_channels.tsv"


def natural_key(name):
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", name)
    if not m:
        raise SystemExit(f"unexpected channel name {name!r}")
    return (m.group(1), int(m.group(2)))


def seeg_good(channels_tsv):
    rows = list(csv.DictReader(open(channels_tsv, encoding="utf-8"), delimiter="\t"))
    out = []
    for r in rows:
        if r["type"] == "SEEG" and r["status"] == "good":
            if r["sampling_frequency"] != "2048" or r["units"] != "\u00b5V":
                raise SystemExit(f"{channels_tsv}: unexpected units/fs for {r['name']}")
            out.append(r["name"])
    return sorted(out, key=natural_key)


def tmet_check(buf, label):
    m = mef.parse_tmet(buf)
    if m["sampling_frequency"] != EXPECTED_FS:
        raise SystemExit(f"{label}: fs {m['sampling_frequency']} != {EXPECTED_FS}")
    if m["units_conversion_factor"] != EXPECTED_UCF:
        raise SystemExit(f"{label}: ucf {m['units_conversion_factor']!r} != {EXPECTED_UCF!r}")
    if m["units_description"] != "microvolts":
        raise SystemExit(f"{label}: units {m['units_description']!r}")
    if m["number_of_discontinuities"] != 1 or m["start_sample"] != 0:
        raise SystemExit(f"{label}: not a single contiguous segment")
    a = round(m["maximum_native_sample_value"] / EXPECTED_UCF)
    b = round(m["minimum_native_sample_value"] / EXPECTED_UCF)
    # tmet native extrema in code units. The writer's sign convention varies
    # per subject (sub-01..07 inverted: maximum_native = -min(code) * ucf;
    # sub-08 direct), so only |extreme| is used for selection and build
    # resolves the polarity against the decoded samples.
    m["code_extreme_abs"] = max(abs(a), abs(b))
    m["native_max_code"], m["native_min_code"] = a, b
    return m


def select(meta_dir, tmet_dir):
    """Per subject: SEEG/good channels (natural-sorted) whose tmet code range
    exceeds int16; take PER_SUBJECT at ranks floor((2k+1)*n/(2*PER_SUBJECT))."""
    rows = []
    for s in SUBJECTS:
        names = seeg_good(Path(meta_dir) / f"sub-{s}.channels.tsv")
        eligible = []
        for ch in names:
            m = tmet_check((Path(tmet_dir) / f"sub-{s}_{ch}.tmet").read_bytes(), f"sub-{s} {ch}")
            if m["code_extreme_abs"] > INT16_MAX:
                eligible.append((ch, m))
        n = len(eligible)
        if n < PER_SUBJECT:
            raise SystemExit(f"sub-{s}: only {n} eligible channels")
        for k in range(PER_SUBJECT):
            idx = (2 * k + 1) * n // (2 * PER_SUBJECT)
            ch, m = eligible[idx]
            rows.append((f"sub-{s}", ch, len(names), n, idx, m["number_of_samples"],
                         m["number_of_blocks"], m["native_max_code"], m["native_min_code"]))
    return rows


SEL_HEADER = ["subject", "channel", "seeg_good_channels", "eligible_channels", "eligible_rank",
              "number_of_samples", "number_of_blocks", "tmet_native_max_code", "tmet_native_min_code"]
FILES_HEADER = ["kind", "subject", "channel", "key", "version_id", "size_bytes", "md5"]


def read_selection(path):
    rows = list(csv.DictReader(open(path, encoding="utf-8"), delimiter="\t"))
    if not rows or list(rows[0].keys()) != SEL_HEADER:
        raise SystemExit(f"{path}: bad header")
    return rows


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("urlquote"); p.add_argument("s")
    p = sub.add_parser("next-token"); p.add_argument("xml")
    p = sub.add_parser("parse-listing"); p.add_argument("dir")
    p = sub.add_parser("tmet-list"); p.add_argument("--meta"); p.add_argument("--keys")
    p = sub.add_parser("select"); p.add_argument("--meta"); p.add_argument("--tmet")
    p = sub.add_parser("version-prefixes"); p.add_argument("--selection")
    p = sub.add_parser("pin"); p.add_argument("--selection"); p.add_argument("--versions")
    a = ap.parse_args()

    if a.cmd == "urlquote":
        print(urllib.parse.quote(a.s, safe=""))
    elif a.cmd == "next-token":
        s = Path(a.xml).read_text(encoding="utf-8")
        m = re.search(r"<NextContinuationToken>([^<]*)</NextContinuationToken>", s)
        print(m.group(1) if m else "")
    elif a.cmd == "parse-listing":
        rows = []
        pages = sorted(Path(a.dir).glob("page_*.xml"), key=lambda p: int(p.stem.split("_")[1]))
        for p in pages:
            s = p.read_text(encoding="utf-8")
            rows += re.findall(r"<Key>([^<]*)</Key><LastModified>[^<]*</LastModified>"
                               r"<ETag>&quot;([^&]*)&quot;</ETag><Size>(\d+)</Size>", s)
        if "<IsTruncated>false</IsTruncated>" not in pages[-1].read_text(encoding="utf-8"):
            raise SystemExit("listing truncated")
        for r in rows:
            print("\t".join(r))
    elif a.cmd == "tmet-list":
        keys = {l.split("\t")[0] for l in open(a.keys, encoding="utf-8")}
        for s in SUBJECTS:
            for ch in seeg_good(Path(a.meta) / f"sub-{s}.channels.tsv"):
                k = channel_key(s, ch, "tmet")
                if k not in keys:
                    raise SystemExit(f"missing {k}")
                print(f"sub-{s}_{ch}\t{k}")
    elif a.cmd == "select":
        print("\t".join(SEL_HEADER))
        for r in select(a.meta, a.tmet):
            print("\t".join(map(str, r)))
    elif a.cmd == "version-prefixes":
        print(f"{PREFIX}/dataset_description.json")
        for s in SUBJECTS:
            print(channels_key(s))
        for r in read_selection(a.selection):
            s = r["subject"][4:]
            print(f"{run_base(s)}_ieeg.mefd/{r['channel']}.timd/")
    elif a.cmd == "pin":
        latest = {}
        for p in Path(a.versions).glob("v_*.xml"):
            s = p.read_text(encoding="utf-8")
            if "<IsTruncated>false</IsTruncated>" not in s:
                raise SystemExit(f"{p}: version listing truncated")
            for key, vid, md5, size in re.findall(
                    r"<Version><Key>([^<]*)</Key><VersionId>([^<]*)</VersionId><IsLatest>true</IsLatest>"
                    r"<LastModified>[^<]*</LastModified><ETag>&quot;([0-9a-f]{32})&quot;</ETag><Size>(\d+)</Size>", s):
                latest[key] = (vid, size, md5)

        def row(kind, subj, ch, key):
            if key not in latest:
                raise SystemExit(f"no single-part latest version for {key}")
            vid, size, md5 = latest[key]
            print("\t".join([kind, subj, ch, key, vid, size, md5]))

        print("\t".join(FILES_HEADER))
        row("dataset_description", "-", "-", f"{PREFIX}/dataset_description.json")
        for s in SUBJECTS:
            row("channels_tsv", f"sub-{s}", "-", channels_key(s))
        for r in read_selection(a.selection):
            s = r["subject"][4:]
            for ext in ("tmet", "tidx", "tdat"):
                row(ext, r["subject"], r["channel"], channel_key(s, r["channel"], ext))


if __name__ == "__main__":
    main()
