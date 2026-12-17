#!/usr/bin/env python3
"""COSMOS-UK 30-min TDT volumetric water content: payload checker and builder.

Pure standard library. Network I/O is done by download.sh (curl); this module
only parses local files.

Subcommands:
  check <zip> <site_id>        validate one API response; prints
                               "data <rows> <content_sha256>" or "nodata 0 <sha>"
  build <data_dir> <recipe_dir> emit samples + index from local downloads
  selftest                     run the parser on synthetic inputs
"""
import hashlib
import io
import json
import os
import re
import sys
import zipfile
from datetime import datetime, timedelta, timezone

DATASET_ID = "ukceh_cosmos_uk_tdt_soil_vwc_30min_i16"
SERIES_ID = "tdt_vwc_i16"
PARAMS = ["tdt%d_vwc" % i for i in range(1, 11)]
YEARS = list(range(2013, 2026))          # complete past calendar years only
RANGE_START = "2013-01-01T00:00:00Z"
RANGE_END = "2025-12-31T23:30:00Z"
SLOT = timedelta(minutes=30)
MIN_COVERAGE = 0.5                       # valid slots / slots in calendar year
MAX_MODE_SHARE = 0.8                     # stuck-sensor / degenerate guard
HEADER_KEYS = ["timestamp", "site-id", "site-name", "date-installed",
               "date-decommissioned", "parameter-id", "parameter-name",
               "parameter-units"]
TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):00Z$")
NUM_RE = re.compile(r"^-?\d+(\.\d+)?$")
VAL_RE = re.compile(r"^(\d{1,3})(?:\.(\d{1,2}))?$")   # accepted lattice form
DEPTH_RE = re.compile(r"^TDT (\d{2}) - Volumetric Water Content at (\d+)cm$")


class PayloadError(Exception):
    pass


def read_member(zip_path, site_id):
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as exc:
        raise PayloadError("not a zip: %s" % exc)
    names = zf.namelist()
    if len(names) != 1:
        raise PayloadError("expected one zip member, got %r" % names)
    name = names[0]
    if not re.fullmatch(r"COSMOS_UK_%s_30M_\d{12}_\d{12}\.csv" % re.escape(site_id), name):
        raise PayloadError("unexpected member name %r" % name)
    if zf.testzip() is not None:
        raise PayloadError("zip CRC failure")
    raw = zf.read(name)
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise PayloadError("member is not utf-8")
    return name, text


def parse_text(text, site_id):
    """Return (header dict, parameter ids, depth_cm list, rows) with rows as
    (datetime, [str values]) in file order. Raises PayloadError."""
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    lines = [l[:-1] if l.endswith("\r") else l for l in lines]
    if len(lines) < 8:
        raise PayloadError("short file (%d lines)" % len(lines))
    header = {}
    for key, line in zip(HEADER_KEYS, lines[:8]):
        parts = line.split(",")
        if parts[0] != key:
            raise PayloadError("header line %r expected key %r" % (line[:60], key))
        header[key] = parts[1:]
    if header["site-id"] != [site_id]:
        raise PayloadError("site-id %r != %s" % (header["site-id"], site_id))
    pids = header["parameter-id"]
    if pids != PARAMS:
        raise PayloadError("parameter-id %r != requested %r" % (pids, PARAMS))
    if header["parameter-units"] != ["%"] * len(PARAMS):
        raise PayloadError("parameter-units %r" % header["parameter-units"])
    depths = []
    for i, pname in enumerate(header["parameter-name"]):
        m = DEPTH_RE.match(pname)
        if not m or int(m.group(1)) != i + 1:
            raise PayloadError("parameter-name %r" % pname)
        depths.append(int(m.group(2)))
    if len(depths) != len(PARAMS):
        raise PayloadError("parameter-name count %d" % len(depths))
    lo = datetime(2013, 1, 1, tzinfo=timezone.utc)
    hi = datetime(2025, 12, 31, 23, 30, tzinfo=timezone.utc)
    rows = []
    prev = None
    for ln, line in enumerate(lines[8:], start=9):
        f = line.split(",")
        if len(f) != 1 + len(PARAMS):
            raise PayloadError("line %d: %d fields" % (ln, len(f)))
        m = TS_RE.match(f[0])
        if not m:
            raise PayloadError("line %d: bad timestamp %r" % (ln, f[0]))
        y, mo, d, h, mi = (int(x) for x in m.groups())
        if mi not in (0, 30):
            raise PayloadError("line %d: off-grid timestamp %s" % (ln, f[0]))
        t = datetime(y, mo, d, h, mi, tzinfo=timezone.utc)
        if t < lo or t > hi:
            raise PayloadError("line %d: timestamp %s outside requested range" % (ln, f[0]))
        if prev is not None and t <= prev:
            raise PayloadError("line %d: non-increasing timestamp %s" % (ln, f[0]))
        prev = t
        vals = f[1:]
        for v in vals:
            if v != "" and not NUM_RE.match(v):
                raise PayloadError("line %d: non-numeric token %r" % (ln, v))
        rows.append((t, vals))
    return header, pids, depths, rows


def content_sha256(text):
    """sha256 of the CSV without its first line (the per-request timestamp)."""
    body = text.split("\n", 1)[1] if "\n" in text else ""
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def cmd_check(zip_path, site_id):
    try:
        _, text = read_member(zip_path, site_id)
        _, _, _, rows = parse_text(text, site_id)
    except PayloadError as exc:
        print("invalid %s" % exc)
        return 1
    n_val = sum(1 for _, vals in rows for v in vals if v != "")
    status = "data" if n_val else "nodata"
    print("%s %d %s" % (status, len(rows), content_sha256(text)))
    return 0


def to_hundredths(s):
    """Decimal string -> integer hundredths, exact (no float)."""
    m = VAL_RE.match(s)
    if not m:
        return None
    frac = (m.group(2) or "").ljust(2, "0")
    return int(m.group(1)) * 100 + int(frac)


def slots_in_year(y):
    return int((datetime(y + 1, 1, 1) - datetime(y, 1, 1)).total_seconds() // 1800)


def read_plan(path):
    out = []
    with open(path) as fh:
        head = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            out.append(dict(zip(head, line.rstrip("\n").split("\t"))))
    return out


def cmd_build(data_dir, recipe_dir):
    dl = os.path.join(data_dir, "downloads", DATASET_ID)
    plan = read_plan(os.path.join(dl, "download_plan.tsv"))
    sample_root = os.path.join(data_dir, "samples", DATASET_ID, SERIES_ID)
    index_dir = os.path.join(data_dir, "index", DATASET_ID)
    filt_dir = os.path.join(data_dir, "filtered", DATASET_ID)
    for d in (sample_root, index_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for name in os.listdir(sample_root):
        if name.endswith(".bin"):
            os.remove(os.path.join(sample_root, name))
    index_rows = []
    stats_rows = []
    for entry in plan:
        site = entry["site_id"]
        if entry["status"] != "data":
            continue
        zpath = os.path.join(dl, entry["file"])
        _, text = read_member(zpath, site)
        if content_sha256(text) != entry["content_sha256"]:
            raise SystemExit("content sha256 mismatch for %s" % site)
        _, pids, depths, rows = parse_text(text, site)
        # group by (probe index, year)
        groups = {}
        for t, vals in rows:
            for j, v in enumerate(vals):
                if v == "":
                    continue
                g = groups.setdefault((j, t.year), [])
                g.append(v)
        for (j, year) in sorted(groups):
            strs = groups[(j, year)]
            n_slots = slots_in_year(year)
            rec = {"site_id": site, "probe": pids[j], "depth_cm": depths[j],
                   "year": year, "slots_in_year": n_slots,
                   "valid_count": len(strs), "missing_count": n_slots - len(strs)}
            reason = "kept"
            ints = []
            for s in strs:
                h = to_hundredths(s)
                if h is None:
                    if NUM_RE.match(s) and "." in s and len(s.split(".")[1]) > 2:
                        raise SystemExit("lattice violation (>2 decimals) %s %s %d: %r"
                                         % (site, pids[j], year, s))
                    reason = "out_of_range"
                    break
                if h > 10000:
                    reason = "out_of_range"
                    break
                ints.append(h)
            if reason == "kept":
                if len(strs) < MIN_COVERAGE * n_slots:
                    reason = "low_coverage"
                else:
                    counts = {}
                    for h in ints:
                        counts[h] = counts.get(h, 0) + 1
                    mode = max(counts.values())
                    if len(counts) < 2:
                        reason = "constant"
                    elif mode > MAX_MODE_SHARE * len(ints):
                        reason = "mode_share_gt_0.8"
            rec["decision"] = reason
            stats_rows.append(rec)
            if reason != "kept":
                continue
            fname = "%s_tdt%02d_%d.bin" % (site, j + 1, year)
            rel = os.path.join("samples", DATASET_ID, SERIES_ID, fname)
            payload = b"".join(h.to_bytes(2, "little", signed=True) for h in ints)
            with open(os.path.join(data_dir, rel), "wb") as fh:
                fh.write(payload)
            index_rows.append({
                "dataset_id": DATASET_ID, "series_id": SERIES_ID,
                "sample_path": rel, "numeric_kind": "int", "bit_width": 16,
                "endianness": "little", "element_size_bytes": 2,
                "sample_size_bytes": len(payload), "value_count": len(ints),
                "site_id": site, "probe": pids[j], "depth_cm": depths[j],
                "year": year, "slots_in_year": n_slots,
                "valid_count": len(ints), "missing_count": n_slots - len(ints),
                "min": min(ints), "max": max(ints),
                "sha256": hashlib.sha256(payload).hexdigest(),
            })
    index_rows.sort(key=lambda r: r["sample_path"])
    with open(os.path.join(index_dir, "samples.jsonl"), "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    cols = ["site_id", "probe", "depth_cm", "year", "slots_in_year",
            "valid_count", "missing_count", "decision"]
    with open(os.path.join(filt_dir, "probe_year_stats.tsv"), "w") as fh:
        fh.write("\t".join(cols) + "\n")
        for r in stats_rows:
            fh.write("\t".join(str(r[c]) for c in cols) + "\n")
    dec = {}
    for r in stats_rows:
        dec[r["decision"]] = dec.get(r["decision"], 0) + 1
    total_vals = sum(r["value_count"] for r in index_rows)
    total_bytes = sum(r["sample_size_bytes"] for r in index_rows)
    sites = len({r["site_id"] for r in index_rows})
    print("build summary samples=%d values=%d bytes=%d sites=%d decisions=%s"
          % (len(index_rows), total_vals, total_bytes, sites, json.dumps(dec, sort_keys=True)))
    if not index_rows:
        raise SystemExit("no samples built")
    return 0


def _synthetic(site, rows_spec):
    head = ["timestamp,2026-12-16T00:00:00Z", "site-id,%s" % site,
            "site-name,Test", "date-installed,2015-01-01T00:00:00Z",
            "date-decommissioned,N/A", "parameter-id," + ",".join(PARAMS),
            "parameter-name," + ",".join(
                "TDT %02d - Volumetric Water Content at %dcm" % (i + 1, d)
                for i, d in enumerate([10, 10, 5, 5, 15, 15, 25, 25, 50, 50])),
            "parameter-units," + ",".join(["%"] * 10)]
    return "\n".join(head + rows_spec) + "\n"


def cmd_selftest():
    assert to_hundredths("36.22") == 3622
    assert to_hundredths("36.2") == 3620
    assert to_hundredths("0.0") == 0
    assert to_hundredths("100") == 10000
    assert to_hundredths("5.07") == 507
    assert to_hundredths("1.234") is None
    assert to_hundredths("-1.0") is None
    assert slots_in_year(2024) == 17568 and slots_in_year(2025) == 17520
    rows = ["2020-01-01T00:00:00Z,36.22,,,,,,,,,", "2020-01-01T00:30:00Z,36.2,1.5,,,,,,,,"]
    text = _synthetic("TEST1", rows)
    _, pids, depths, parsed = parse_text(text, "TEST1")
    assert pids == PARAMS and depths[2] == 5 and len(parsed) == 2
    assert parsed[1][1][:2] == ["36.2", "1.5"]
    for bad in (["2020-01-01T00:00:00Z,36.22,,,,,,,,"],               # field count
                ["2020-01-01T00:15:00Z,36.22,,,,,,,,,"],              # off grid
                ["2020-01-01T00:30:00Z,1,,,,,,,,,", "2020-01-01T00:00:00Z,1,,,,,,,,,"],
                ["2020-01-01T00:00:00Z,NaN,,,,,,,,,"],
                ["2026-01-01T00:00:00Z,1,,,,,,,,,"]):
        try:
            parse_text(_synthetic("TEST1", bad), "TEST1")
        except PayloadError:
            pass
        else:
            raise AssertionError("accepted bad rows %r" % bad)
    try:
        parse_text(text, "OTHER")
    except PayloadError:
        pass
    else:
        raise AssertionError("accepted wrong site")
    # zip round trip
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("COSMOS_UK_TEST1_30M_202001010000_202012312330.csv", text)
    tmp = "/tmp/autocollect/%s_selftest.zip" % DATASET_ID
    os.makedirs(os.path.dirname(tmp), exist_ok=True)
    with open(tmp, "wb") as fh:
        fh.write(buf.getvalue())
    name, back = read_member(tmp, "TEST1")
    assert back == text and content_sha256(back) == content_sha256(text.replace("2026-12-16T00:00:00Z", "X"))
    os.remove(tmp)
    print("selftest ok")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "check" and len(argv) == 4:
        return cmd_check(argv[2], argv[3])
    if len(argv) >= 2 and argv[1] == "build" and len(argv) == 4:
        return cmd_build(argv[2], argv[3])
    if len(argv) == 2 and argv[1] == "selftest":
        return cmd_selftest()
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
