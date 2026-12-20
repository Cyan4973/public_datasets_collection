#!/usr/bin/env python3
"""Validate, build and verify gracefo_l1a_lri_phasemeter_quadrant_phase_u64.

Subcommands
  selftest            synthetic tarball + LRI1A/LHK1A text round trip through both parsers
  probe-role          role check on a 512 KiB tarball prefix (used by discover.sh only)
  validate-downloads  semantic check of every pinned LRI tarball (used by download.sh)
  build               emit one raw <u8 (uint64 LE) phase0 sample per pinned day
  verify              independently re-derive every sample and check index/manifest/policy

Source members, inside the daily JPL RL04 Level-1A tarball
``gracefo_1A_<YYYY-MM-DD>_RL04.ascii.LRI.tgz``:
  * ``LRI1A_<date>_C_04.txt``: GRACE C LRI phase records (~9.664 Hz). This is the
    payload. The emitted value per record is the 64-bit quadrant-0 phasemeter
    accumulator (phase0_int << 32) | phase0_frac, both words decimal unsigned
    32-bit integers in the file.
  * ``LHK1A_<date>_C_04.txt``: GRACE C LRI housekeeping, used only to confirm the
    LRI role of GRACE C (reference/'master' vs transponder) for the day.
Every member is md5-hashed against the tarball's ``checksum`` member; nothing
else is kept.

LRI1A row layout: rcv_time, rcvtime_frac, GRACEFO_id, prod_flag, qualflg are
always present; the following variables are present only when the matching
prod_flag bit is set (bit 0 rightmost). Column positions are therefore derived
per row from the header's variable list and prod_flag flag_meanings, never
hard-coded.

Missing-value policy (shared by build and verify): LRI1A has no fill value.
A row whose prod_flag lacks both phase0_int and phase0_frac carries no value
and is excluded (counted per sample in the index). A row with only one of the
two words is fatal. Both words must be decimal integers in [0, 2^32). Each row
must have exactly 5 + popcount(defined prod_flag bits) tokens and GRACEFO_id C.
Receiver time (rcv_time s + rcvtime_frac ns, LRI time) must be strictly
increasing, with every step > half the nominal 103,476,821 ns sample interval,
and every row must fall inside the file's UTC day (+-60 s). Gaps (steps > 1.5
intervals) are not filled; they are listed in the index. The data-row count
must equal the header num_records and reach MIN_RECORDS. qualflg (phase break /
gap restart flags) and prod_flag patterns are counted, never used to drop rows.
No unwrapping, differencing or reordering: values are stored in record order,
including the native counter wraps.
"""
from __future__ import annotations

import argparse
import array
import datetime as dt
import hashlib
import io
import json
import re
import struct
import sys
import tarfile
import tomllib
import zlib
from pathlib import Path

sys.dont_write_bytecode = True

DATASET_ID = "gracefo_l1a_lri_phasemeter_quadrant_phase_u64"
SERIES_ID = "gracefo_c_lri1a_phase0_accumulator_u64"
EXPECTED_FILES = 30
DAY_SECONDS = 86_400
MIN_RECORDS = 400_000
STEP_NS = 103_476_821          # nominal LRI1A sample interval (observed steps 103476821/103476822 ns)
STEP_TOL_NS = 5
TITLE = "GRACE-FO Level-1A LRI Phase Data"
LHK_TITLE_PREFIX = "GRACE-FO Level-1A LRI"
LICENSE_URL = "https://science.nasa.gov/earth-science/earth-science-data/data-information-policy"
DOI = "10.5067/GFJPL-L1A04"
END_MARK = "# End of YAML header"
EPOCH_DATE = dt.date(2000, 1, 1)
FIXED = ("rcv_time", "rcvtime_frac", "GRACEFO_id", "prod_flag", "qualflg")
COND = ("piston_phase", "phase0_int", "phase0_frac", "phase1_int", "phase1_frac", "phase2_int",
        "phase2_frac", "phase3_int", "phase3_frac", "fftSnr", "noise8_9", "noise11_12")
# Reference-role test on the phase itself: within each window of WINDOW consecutive
# nominal steps, the 5..95 % spread of the per-step phase0_int increment must exceed
# MIN_DOPPLER_SPREAD counts. As reference, GRACE C sees the Doppler-shifted beat note
# (probe: >= 385 counts per 10-min window on 2021-03-01); as transponder it is
# offset-phase-locked and the increment is flat (probe: 1 count over 60,000 rows on
# 2022-06-14).
WINDOW = 6000
MIN_DOPPLER_SPREAD = 50
# Housekeeping role test: pdh_error_max (cavity Pound-Drever-Hall lock error) must be
# nonzero in at least MIN_PDH_NONZERO of its reports, and no 'role: <x>' record other
# than 'role: master' may appear.
MIN_PDH_NONZERO = 0.9
MIN_PDH_REPORTS = 100
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
MD5_LINE_RE = re.compile(r"^([0-9a-f]{32})  (\S+)$")
U32 = 1 << 32
U64 = 1 << 64


class RecipeError(RuntimeError):
    pass


def require(cond: bool, message: str) -> None:
    if not cond:
        raise RecipeError(message)


def data_root(repo_root: Path, data_dir: str) -> Path:
    path = Path(data_dir)
    return path if path.is_absolute() else repo_root / path


def day_start(date: dt.date) -> int:
    """LRI time tags count seconds from 2000-01-01 12:00:00."""
    return (date - EPOCH_DATE).days * DAY_SECONDS - 43_200


def lri_member(date: dt.date) -> str:
    return f"LRI1A_{date.isoformat()}_C_04.txt"


def lhk_member(date: dt.date) -> str:
    return f"LHK1A_{date.isoformat()}_C_04.txt"


def read_sources(path: Path, expected: int = EXPECTED_FILES) -> list[dict[str, str]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    header = lines[0].split("\t")
    want = ["candidate_index", "date", "filename", "size_bytes", "last_modified", "etag", "sha256", "url"]
    require(header == want, f"unexpected sources.tsv header {header}")
    rows = [dict(zip(header, line.split("\t"))) for line in lines[1:] if line.strip()]
    require(len(rows) == expected, f"sources.tsv has {len(rows)} rows, expected {expected}")
    dates = [r["date"] for r in rows]
    require(dates == sorted(set(dates)), "sources.tsv dates must be unique and sorted")
    for r in rows:
        require(r["filename"] == f"gracefo_1A_{r['date']}_RL04.ascii.LRI.tgz", f"bad filename {r['filename']}")
        require(r["sha256"] == "pending" or SHA_RE.match(r["sha256"]) is not None, f"bad sha256 for {r['date']}")
    return rows


# ---------------------------------------------------------------------------
# Tarball reading (build path: streaming 'r|gz', one pass, md5 of every member)
# ---------------------------------------------------------------------------

def parse_checksum(text: str) -> dict[str, str]:
    out: dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        m = MD5_LINE_RE.match(line)
        require(m is not None, f"malformed checksum line {line!r}")
        md5, name = m.groups()
        require(name not in out, f"duplicate checksum entry {name}")
        out[name] = md5
    return out


def stream_tarball(path: Path, wanted: tuple[str, ...]) -> tuple[dict[str, bytes], dict]:
    """Return the wanted members' bytes; md5 every member and check against 'checksum'."""
    digests: dict[str, str] = {}
    kept: dict[str, bytes] = {}
    checksum_text: str | None = None
    with tarfile.open(path, mode="r|gz") as tf:
        for info in tf:
            require(info.isreg(), f"{path.name}: non-regular member {info.name}")
            require("/" not in info.name and info.name not in ("", ".", ".."), f"{path.name}: odd member {info.name}")
            fh = tf.extractfile(info)
            require(fh is not None, f"{path.name}: unreadable member {info.name}")
            if info.name == "checksum":
                require(checksum_text is None, f"{path.name}: duplicate checksum member")
                checksum_text = fh.read().decode("ascii")
                continue
            require(info.name not in digests, f"{path.name}: duplicate member {info.name}")
            h = hashlib.md5()
            keep = info.name in wanted
            parts = []
            n = 0
            while True:
                chunk = fh.read(1 << 22)
                if not chunk:
                    break
                h.update(chunk)
                n += len(chunk)
                if keep:
                    parts.append(chunk)
            require(n == info.size, f"{path.name}: short member {info.name}")
            digests[info.name] = h.hexdigest()
            if keep:
                kept[info.name] = b"".join(parts)
    for name in wanted:
        require(name in kept, f"{path.name}: member {name} missing")
    require(checksum_text is not None, f"{path.name}: checksum member missing")
    listed = parse_checksum(checksum_text)
    extra = sorted(set(listed) - set(digests))
    require(not extra, f"{path.name}: checksum lists absent members {extra}")
    for name, md5 in listed.items():
        require(digests[name] == md5, f"{path.name}: md5 mismatch for {name}")
    for name in wanted:
        require(name in listed, f"{path.name}: kept member {name} not covered by checksum")
    return kept, {
        "members": sorted(digests),
        "unlisted_members": sorted(set(digests) - set(listed)),
        "member_md5": {name: digests[name] for name in wanted},
    }


# ---------------------------------------------------------------------------
# Header parsing
# ---------------------------------------------------------------------------

def split_member(text: str) -> tuple[str, str]:
    idx = text.find("\n" + END_MARK + "\n")
    require(idx >= 0, "end-of-YAML marker not found")
    return text[:idx], text[idx + len(END_MARK) + 2:]


def header_scalar(lines: list[str], key: str) -> str:
    vals = [ln.split(":", 1)[1].strip() for ln in lines if re.match(rf"^\s+{re.escape(key)}:", ln)]
    require(len(vals) == 1, f"header key {key} appears {len(vals)} times")
    return vals[0]


def parse_lri_header(header: str, date: dt.date) -> dict:
    lines = header.splitlines()
    require(lines and lines[0].strip() == "header:", "LRI1A header does not start with 'header:'")
    facts = {k: header_scalar(lines, k) for k in (
        "num_records", "title", "platform", "product_version", "license", "id", "source", "instrument",
        "processing_level", "software_version", "time_coverage_start")}
    facts["num_records"] = int(facts["num_records"])
    facts["input_software_versions"] = sorted(set(re.findall(r"INPUT FILE SOFTWARE VERSION\s*: LRI1A<-(\S+?)\"", header)))
    try:
        start = next(i for i, ln in enumerate(lines) if ln.strip() == "variables:")
    except StopIteration as exc:
        raise RecipeError("no variables: section") from exc
    names: list[str] = []
    comments: list[str] = []
    for ln in lines[start + 1:]:
        m = re.match(r"^    - (\w+):\s*$", ln)
        if m:
            names.append(m.group(1))
            continue
        m = re.match(r"^        comment: (.*?)\s*$", ln)
        if m:
            require(len(comments) == len(names) - 1, f"comment out of place: {ln!r}")
            comments.append(m.group(1))
    require(len(comments) == len(names), "every variable needs a comment")
    require(tuple(names[:5]) == FIXED, f"leading variables {names[:5]} != {FIXED}")
    for k, c in enumerate(comments[:4], 1):
        require(re.fullmatch(rf"{k}(st|nd|rd|th) column", c) is not None, f"fixed column comment {c!r}")
    for c in comments[4:]:
        require(c == "next column, if prod_flag bit set", f"conditional column comment {c!r}")
    # prod_flag bit meanings, in bit order.
    pf_start = header.index("    - prod_flag:")
    pf_end = header.index("    - qualflg:")
    bits = re.findall(r"^\s+- bit (\d+)\s*=?\s*([A-Za-z]\w*)\s*$", header[pf_start:pf_end], flags=re.M)
    bitmap: dict[int, str] = {}
    for b, name in bits:
        require(int(b) not in bitmap, f"prod_flag bit {b} described twice")
        bitmap[int(b)] = name
    cond = names[5:]
    require(tuple(cond) == COND, f"conditional variables {cond} != {COND}")
    require([bitmap.get(i) for i in range(len(cond))] == cond,
            f"prod_flag bit meanings {bitmap} do not match conditional variable order {cond}")
    facts["variables"] = names
    facts["cond"] = cond
    return facts


def check_lri_header(facts: dict, date: dt.date) -> None:
    require(facts["title"] == TITLE, f"title {facts['title']!r}")
    require(facts["platform"] == "GRACE C", f"platform {facts['platform']!r}")
    require(facts["source"] == "LRI phase data from GRACE C", f"source {facts['source']!r}")
    require(facts["instrument"] == "LRI", f"instrument {facts['instrument']!r}")
    require(facts["processing_level"] == "1A", f"processing_level {facts['processing_level']!r}")
    require(facts["product_version"] == "04", f"product_version {facts['product_version']!r}")
    require(facts["license"] == LICENSE_URL, f"license {facts['license']!r}")
    require(facts["id"] == DOI, f"id {facts['id']!r}")
    require(facts["time_coverage_start"].startswith(date.isoformat()), "time_coverage_start date mismatch")


def parse_lhk(raw: bytes, date: dt.date) -> dict:
    """Role evidence from the GRACE C LRI housekeeping member."""
    header, body = split_member(raw.decode("latin-1"))   # housekeeping is only scanned for role records
    lines = header.splitlines()
    require(header_scalar(lines, "platform") == "GRACE C", "LHK1A platform")
    require(header_scalar(lines, "id") == DOI, "LHK1A id")
    require(header_scalar(lines, "license") == LICENSE_URL, "LHK1A license")
    require(header_scalar(lines, "title").startswith(LHK_TITLE_PREFIX), "LHK1A title")
    require(header_scalar(lines, "time_coverage_start").startswith(date.isoformat()), "LHK1A date")
    return lhk_role_stats(body)


def lhk_role_stats(body: str) -> dict:
    pdh_total = pdh_nonzero = 0
    roles: dict[str, int] = {}
    for line in body.splitlines():
        tok = line.split(None, 7)
        if len(tok) < 8:
            continue
        name = tok[7].strip()
        if name.lower() == "pdh_error_max":
            pdh_total += 1
            if tok[6] not in ("0", "-0"):
                pdh_nonzero += 1
        elif name.startswith("role"):
            roles[name] = roles.get(name, 0) + 1
    return {"pdh_reports": pdh_total, "pdh_nonzero": pdh_nonzero, "role_records": roles}


def check_lhk_role(stats: dict, label: str, min_reports: int = MIN_PDH_REPORTS) -> None:
    bad = sorted(r for r in stats["role_records"] if r != "role: master")
    require(not bad, f"{label}: GRACE C LRI role records {bad} (only 'role: master' allowed)")
    require(stats["pdh_reports"] >= min_reports, f"{label}: only {stats['pdh_reports']} pdh_error_max reports")
    require(stats["pdh_nonzero"] >= MIN_PDH_NONZERO * stats["pdh_reports"],
            f"{label}: pdh_error_max nonzero in {stats['pdh_nonzero']}/{stats['pdh_reports']} reports "
            "(cavity lock inactive: GRACE C not the LRI reference)")


# ---------------------------------------------------------------------------
# LRI1A row parsing (build path)
# ---------------------------------------------------------------------------

def doppler_windows(ints: list[int], nominal: list[bool], window: int = WINDOW) -> list[int]:
    """5..95 % spread of the phase0_int increment (mod 2^31) per window of nominal steps."""
    incs = [(ints[i + 1] - ints[i]) % (1 << 31) for i in range(len(ints) - 1) if nominal[i]]
    out = []
    for s in range(0, len(incs) - window + 1, window):
        w = sorted(incs[s:s + window])
        out.append(w[(95 * window) // 100] - w[(5 * window) // 100])
    return out


def parse_lri(raw: bytes, date: dt.date, min_records: int = MIN_RECORDS, window: int = WINDOW,
              check: bool = True) -> dict:
    header, body = split_member(raw.decode("ascii"))
    facts = parse_lri_header(header, date)
    if check:
        check_lri_header(facts, date)
    cond = facts["cond"]
    i_int = cond.index("phase0_int")
    i_frac = cond.index("phase0_frac")
    t_lo = (day_start(date) - 60) * 10**9
    t_hi = (day_start(date) + DAY_SECONDS + 60) * 10**9
    values = array.array("Q")
    ints: list[int] = []
    times: list[int] = []
    layout_cache: dict[str, tuple[int, int, int]] = {}
    prod_flags: dict[str, int] = {}
    qual: dict[str, int] = {}
    missing_phase0 = 0
    prev_t = None
    rows = body.split("\n")
    if rows and rows[-1] == "":
        rows.pop()
    for line_no, row in enumerate(rows, 1):
        tok = row.split()
        require(len(tok) >= 5, f"row {line_no}: too few tokens")
        pf = tok[3]
        lay = layout_cache.get(pf)
        if lay is None:
            require(len(pf) == 16 and set(pf) <= {"0", "1"}, f"row {line_no}: prod_flag {pf!r}")
            set_bits = [b for b in range(16) if pf[15 - b] == "1"]
            require(all(b < len(cond) for b in set_bits), f"row {line_no}: undefined prod_flag bit in {pf}")
            has_i, has_f = i_int in set_bits, i_frac in set_bits
            require(has_i == has_f, f"row {line_no}: prod_flag {pf} has only one phase0 word")
            if has_i:
                lay = (5 + len(set_bits), 5 + set_bits.index(i_int), 5 + set_bits.index(i_frac))
            else:
                lay = (5 + len(set_bits), -1, -1)
            layout_cache[pf] = lay
        ntok, p_int, p_frac = lay
        require(len(tok) == ntok, f"row {line_no}: {len(tok)} tokens, prod_flag {pf} implies {ntok}")
        require(tok[2] == "C", f"row {line_no}: GRACEFO_id {tok[2]!r}")
        require(tok[0].isdigit() and tok[1].isdigit() and len(tok[1]) <= 9, f"row {line_no}: time tag")
        t = int(tok[0]) * 10**9 + int(tok[1])
        require(t_lo <= t <= t_hi, f"row {line_no}: time tag outside the UTC day")
        require(prev_t is None or t - prev_t > STEP_NS // 2, f"row {line_no}: time tag step <= half interval")
        prev_t = t
        prod_flags[pf] = prod_flags.get(pf, 0) + 1
        qual[tok[4]] = qual.get(tok[4], 0) + 1
        if p_int < 0:
            missing_phase0 += 1
            continue
        a, b = tok[p_int], tok[p_frac]
        require(a.isdigit() and b.isdigit(), f"row {line_no}: phase0 words {a!r} {b!r}")
        hi, lo = int(a), int(b)
        require(hi < U32 and lo < U32, f"row {line_no}: phase0 word out of uint32 range")
        values.append((hi << 32) | lo)
        ints.append(hi)
        times.append(t)
    n_rows = len(rows)
    require(n_rows == facts["num_records"], f"row count {n_rows} != header num_records {facts['num_records']}")
    n = len(values)
    require(n >= min_records, f"only {n} phase0 records (< {min_records})")
    steps = [times[i + 1] - times[i] for i in range(n - 1)]
    nominal = [abs(s - STEP_NS) <= STEP_TOL_NS for s in steps]
    gaps = [[i + 1, s] for i, s in enumerate(steps) if s > (3 * STEP_NS) // 2]
    off_lattice = sum(1 for s, ok in zip(steps, nominal) if not ok and s <= (3 * STEP_NS) // 2)
    spreads = doppler_windows(ints, nominal, window)
    require(spreads, "no complete Doppler window")
    incs = sorted((ints[i + 1] - ints[i]) % (1 << 31) for i in range(n - 1) if nominal[i])
    for k in qual:
        require(len(k) == 8 and set(k) <= {"0", "1"}, f"qualflg {k!r}")
    return {
        "facts": facts,
        "values": values,
        "rows": n_rows,
        "records": n,
        "missing_phase0_rows": missing_phase0,
        "prod_flag_counts": prod_flags,
        "qualflg_counts": qual,
        "qualflg_bit0_rows": sum(c for k, c in qual.items() if k[-1] == "1"),
        "qualflg_bit1_rows": sum(c for k, c in qual.items() if k[-2] == "1"),
        "first_time_ns": times[0],
        "last_time_ns": times[-1],
        "nominal_steps": sum(nominal),
        "off_lattice_steps": off_lattice,
        "gaps": gaps,
        "int_increment_p01_p50_p99": [incs[len(incs) // 100], incs[len(incs) // 2], incs[(99 * len(incs)) // 100]],
        "doppler_window_spread_min": min(spreads),
        "doppler_windows": len(spreads),
    }


def check_reference_phase(parsed: dict, label: str) -> None:
    require(parsed["doppler_window_spread_min"] > MIN_DOPPLER_SPREAD,
            f"{label}: flat phase0 increment (min window spread {parsed['doppler_window_spread_min']} counts): "
            "GRACE C looks like the offset-locked transponder")


def to_le_bytes(values: array.array) -> bytes:
    out = array.array("Q", values)
    require(out.itemsize == 8, "array 'Q' is not 8 bytes")
    if sys.byteorder != "little":
        out.byteswap()
    return out.tobytes()


# ---------------------------------------------------------------------------
# Independent verify path: random-access tar, regex row parse, struct packing
# ---------------------------------------------------------------------------

ROW_HEAD_RE = re.compile(r"^(\d+) (\d{1,9}) C\s+([01]{16})\s+([01]{8})((?:\s+\S+)*)\s*$")


def verify_extract(path: Path, names: tuple[str, ...]) -> dict[str, bytes]:
    out = {}
    with tarfile.open(path, mode="r:gz") as tf:
        listed = parse_checksum(tf.extractfile("checksum").read().decode("ascii"))
        for name in names:
            body = tf.extractfile(name).read()
            require(listed.get(name) == hashlib.md5(body).hexdigest(), f"{path.name}: checksum mismatch for {name}")
            out[name] = body
    return out


def verify_rederive(raw: bytes) -> tuple[bytes, list[int], int]:
    text = raw.decode("ascii")
    pos = text.index("\n" + END_MARK + "\n") + len(END_MARK) + 2
    header = text[:pos]
    order = re.findall(r"^    - (\w+):$", header[header.index("  variables:"):], flags=re.M)
    cond = order[5:]
    k_int, k_frac = cond.index("phase0_int"), cond.index("phase0_frac")
    out = io.BytesIO()
    times = []
    skipped = 0
    for line in text[pos:].splitlines():
        m = ROW_HEAD_RE.match(line)
        require(m is not None, f"verify: unparsable row {line[:80]!r}")
        flags = m.group(3)[::-1]          # flags[k] is bit k
        rest = m.group(5).split()
        require(len(rest) == flags.count("1"), "verify: token count vs prod_flag")
        if flags[k_int] != "1":
            require(flags[k_frac] != "1", "verify: lone phase0_frac")
            skipped += 1
            continue
        hi = int(rest[flags[:k_int].count("1")])
        lo = int(rest[flags[:k_frac].count("1")])
        require(0 <= hi < U32 and 0 <= lo < U32, "verify: word range")
        out.write(struct.pack("<Q", hi * U32 + lo))
        times.append(int(m.group(1)) * 10**9 + int(m.group(2)))
    return out.getvalue(), times, skipped


# ---------------------------------------------------------------------------
# Subcommands
# ---------------------------------------------------------------------------

def tarball_path(root: Path, row: dict) -> Path:
    return root / "downloads" / DATASET_ID / "tgz" / row["filename"]


def cmd_probe_role(args) -> int:
    """Role check from a tarball prefix (first member LHK1A_<date>_C_04.rpt/.txt)."""
    date = dt.date.fromisoformat(args.date)
    out = zlib.decompressobj(31).decompress(args.prefix.read_bytes())
    off = 0
    while off + 512 <= len(out):
        h = out[off:off + 512]
        name = h[:100].rstrip(b"\0").decode()
        size = int(h[124:136].rstrip(b"\0 ") or b"0", 8)
        if name == lhk_member(date):
            body = out[off + 512:off + 512 + size]
            i = body.find(("\n" + END_MARK + "\n").encode())
            require(i >= 0, f"{date}: LHK1A header not in prefix")
            text = body[i + len(END_MARK) + 2:].decode("ascii", errors="replace")
            text = text[:text.rfind("\n")]
            stats = lhk_role_stats(text)
            check_lhk_role(stats, str(date), min_reports=50)
            print(f"{date}\tprefix_role_ok\tpdh_nonzero={stats['pdh_nonzero']}/{stats['pdh_reports']}\t"
                  f"roles={stats['role_records']}")
            return 0
        off += 512 + ((size + 511) // 512) * 512
    raise RecipeError(f"{date}: {lhk_member(date)} not found in prefix")


def cmd_validate(args) -> int:
    root = data_root(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    total = 0
    for row in rows:
        path = tarball_path(root, row)
        require(path.is_file(), f"missing download {path}")
        require(path.stat().st_size == int(row["size_bytes"]), f"{path.name}: size mismatch")
        date = dt.date.fromisoformat(row["date"])
        try:
            kept, info = stream_tarball(path, (lhk_member(date), lri_member(date)))
            role = parse_lhk(kept[lhk_member(date)], date)
            check_lhk_role(role, str(date))
            header, _ = split_member(kept[lri_member(date)][:300000].decode("ascii", errors="replace"))
            facts = parse_lri_header(header, date)
            check_lri_header(facts, date)
            require(facts["num_records"] >= MIN_RECORDS, f"num_records {facts['num_records']} < {MIN_RECORDS}")
        except (RecipeError, tarfile.TarError, OSError, EOFError, ValueError, zlib.error) as exc:
            if args.quarantine:
                path.rename(path.with_name(path.name + ".invalid"))
                print(f"QUARANTINED {path.name}: {exc}", file=sys.stderr)
            raise RecipeError(f"{path.name}: {exc}") from exc
        total += path.stat().st_size
        print(f"valid date={row['date']} members={len(info['members'])} unlisted={info['unlisted_members']} "
              f"lri_md5={info['member_md5'][lri_member(date)]} records={facts['num_records']} "
              f"pdh_nonzero={role['pdh_nonzero']}/{role['pdh_reports']} roles={role['role_records']}")
    print(f"validate_ok files={len(rows)} bytes={total}")
    return 0


def cmd_build(args) -> int:
    selftest()
    root = data_root(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    idx_dir = root / "index" / DATASET_ID
    filt_dir = root / "filtered" / DATASET_ID
    for d in (out_dir, idx_dir, filt_dir):
        d.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.bin"):
        stale.unlink()
    index_rows = []
    hashes = set()
    total_bytes = 0
    total_values = 0
    for row in rows:
        date = dt.date.fromisoformat(row["date"])
        path = tarball_path(root, row)
        require(path.stat().st_size == int(row["size_bytes"]), f"{path.name}: size mismatch")
        if row["sha256"] != "pending":
            h = hashlib.sha256()
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 22), b""):
                    h.update(chunk)
            require(h.hexdigest() == row["sha256"], f"{path.name}: sha256 mismatch")
        kept, info = stream_tarball(path, (lhk_member(date), lri_member(date)))
        role = parse_lhk(kept.pop(lhk_member(date)), date)
        check_lhk_role(role, str(date))
        parsed = parse_lri(kept.pop(lri_member(date)), date)
        check_reference_phase(parsed, str(date))
        payload = to_le_bytes(parsed["values"])
        n = parsed["records"]
        require(len(payload) == 8 * n, "payload size mismatch")
        stored = array.array("Q", payload)
        if sys.byteorder != "little":
            stored.byteswap()
        vmin, vmax = min(stored), max(stored)
        require(vmin < vmax, f"{date}: constant series")
        distinct = len(set(stored))
        wraps = sum(1 for i in range(n - 1) if stored[i + 1] < stored[i])
        digest = hashlib.sha256(payload).hexdigest()
        require(digest not in hashes, f"{date}: duplicate sample payload")
        hashes.add(digest)
        rel = f"samples/{DATASET_ID}/{SERIES_ID}/LRI1A_{date.isoformat()}_C_phase0.u64le.bin"
        (root / rel).write_bytes(payload)
        facts = parsed["facts"]
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "uint",
            "bit_width": 64,
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": n,
            "shape": [n],
            "axes": ["lri1a_record"],
            "units": "phasemeter counts, 32.32 fixed point (phase0_int << 32 | phase0_frac)",
            "date": date.isoformat(),
            "source_file": row["filename"],
            "source_member": lri_member(date),
            "source_member_md5": info["member_md5"][lri_member(date)],
            "role_member": lhk_member(date),
            "role_member_md5": info["member_md5"][lhk_member(date)],
            "tar_members": info["members"],
            "tar_members_not_in_checksum": info["unlisted_members"],
            "num_records": facts["num_records"],
            "records": n,
            "missing_phase0_rows": parsed["missing_phase0_rows"],
            "prod_flag_counts": parsed["prod_flag_counts"],
            "qualflg_counts": parsed["qualflg_counts"],
            "qualflg_bit0_rows": parsed["qualflg_bit0_rows"],
            "qualflg_bit1_rows": parsed["qualflg_bit1_rows"],
            "first_rcv_time_ns": parsed["first_time_ns"],
            "last_rcv_time_ns": parsed["last_time_ns"],
            "nominal_steps": parsed["nominal_steps"],
            "off_lattice_steps": parsed["off_lattice_steps"],
            "gap_count": len(parsed["gaps"]),
            "gaps_index_step_ns": parsed["gaps"],
            "phase0_int_increment_p01_p50_p99": parsed["int_increment_p01_p50_p99"],
            "doppler_window_spread_min": parsed["doppler_window_spread_min"],
            "doppler_windows": parsed["doppler_windows"],
            "lhk_pdh_error_max_nonzero": role["pdh_nonzero"],
            "lhk_pdh_error_max_reports": role["pdh_reports"],
            "lhk_role_records": role["role_records"],
            "software_version": facts["software_version"],
            "input_software_versions": facts["input_software_versions"],
            "u64_wraps": wraps,
            "min": vmin,
            "max": vmax,
            "distinct_count": distinct,
            "sha256": digest,
        })
        total_bytes += len(payload)
        total_values += n
        print(f"sample date={date} records={n} rows={parsed['rows']} no_phase0={parsed['missing_phase0_rows']} "
              f"gaps={len(parsed['gaps'])} offlat={parsed['off_lattice_steps']} "
              f"qual0={parsed['qualflg_bit0_rows']} qual1={parsed['qualflg_bit1_rows']} "
              f"inc={parsed['int_increment_p01_p50_p99']} dop_min={parsed['doppler_window_spread_min']} "
              f"pdh={role['pdh_nonzero']}/{role['pdh_reports']} pf={sorted(parsed['prod_flag_counts'])} "
              f"wraps={wraps} distinct={distinct} bytes={len(payload)}")
    with open(idx_dir / "samples.jsonl", "w", encoding="utf-8") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    stats = {
        "samples": len(index_rows),
        "total_values": total_values,
        "total_bytes": total_bytes,
        "days_with_gaps": [r["date"] for r in index_rows if r["gap_count"]],
        "days_with_missing_phase0_rows": [r["date"] for r in index_rows if r["missing_phase0_rows"]],
        "days_with_qualflg": [r["date"] for r in index_rows if r["qualflg_bit0_rows"] or r["qualflg_bit1_rows"]],
        "prod_flag_patterns": sorted({p for r in index_rows for p in r["prod_flag_counts"]}),
        "software_versions": sorted({r["software_version"] for r in index_rows}),
        "global_min": min(r["min"] for r in index_rows),
        "global_max": max(r["max"] for r in index_rows),
    }
    (filt_dir / "ingest_stats.json").write_text(json.dumps(stats, indent=2, sort_keys=True) + "\n")
    print(f"build_ok samples={len(index_rows)} values={total_values} bytes={total_bytes}")
    return 0


def cmd_verify(args) -> int:
    selftest()
    root = data_root(args.repo_root, args.data_dir)
    rows = read_sources(args.sources)
    manifest = tomllib.loads(args.manifest.read_text(encoding="utf-8"))
    series = [s for s in manifest["series"] if s["id"] == SERIES_ID]
    require(len(series) == 1, "manifest series missing")
    series = series[0]
    require(series["numeric_kind"] == "uint" and series["bit_width"] == 64 and series["role"] == "primary",
            "manifest series type")
    idx_rows = [json.loads(ln) for ln in (root / "index" / DATASET_ID / "samples.jsonl").read_text().splitlines()]
    require(len(idx_rows) == len(rows), f"index has {len(idx_rows)} rows, expected {len(rows)}")
    out_dir = root / "samples" / DATASET_ID / SERIES_ID
    on_disk = sorted(p.name for p in out_dir.iterdir())
    require(on_disk == sorted(Path(r["sample_path"]).name for r in idx_rows), "sample files != index rows")
    seen = set()
    total_bytes = 0
    counts = []
    for row, ir in zip(rows, idx_rows):
        date = dt.date.fromisoformat(row["date"])
        require(ir["date"] == row["date"] and ir["source_file"] == row["filename"], f"{date}: index order")
        for key, val in (("dataset_id", DATASET_ID), ("series_id", SERIES_ID), ("numeric_kind", "uint"),
                         ("bit_width", 64), ("endianness", "little"), ("element_size_bytes", 8)):
            require(ir[key] == val, f"{date}: index {key}={ir[key]!r}")
        bodies = verify_extract(tarball_path(root, row), (lhk_member(date), lri_member(date)))
        # Role: housekeeping (independent regex scan) ...
        lhk_text = bodies[lhk_member(date)].decode("latin-1")
        pdh = re.findall(r"^\S+ \S+ \S+ C \S+ \S+ (-?\d+) [Pp][Dd][Hh]_[Ee][Rr][Rr][Oo][Rr]_[Mm][Aa][Xx]\s*$",
                         lhk_text, flags=re.M)
        roles = set(re.findall(r"^\S+ \S+ \S+ C \S+ \S+ \S+ (role.*?)\s*$", lhk_text, flags=re.M))
        require(roles <= {"role: master"}, f"{date}: role records {roles}")
        nz = sum(1 for p in pdh if int(p) != 0)
        require(len(pdh) >= MIN_PDH_REPORTS and nz >= MIN_PDH_NONZERO * len(pdh), f"{date}: pdh {nz}/{len(pdh)}")
        require(ir["lhk_pdh_error_max_nonzero"] == nz and ir["lhk_pdh_error_max_reports"] == len(pdh),
                f"{date}: index pdh counts")
        # ... and payload.
        expected, times, skipped = verify_rederive(bodies[lri_member(date)])
        del bodies
        sample = (root / ir["sample_path"]).read_bytes()
        require(sample == expected, f"{date}: sample bytes differ from independent re-derivation")
        n = len(sample) // 8
        require(ir["records"] == n == len(times) and ir["value_count"] == n and ir["shape"] == [n], f"{date}: counts")
        require(ir["missing_phase0_rows"] == skipped, f"{date}: missing phase0 rows")
        require(ir["sample_size_bytes"] == len(sample), f"{date}: size")
        require(n >= MIN_RECORDS, f"{date}: too few records")
        require(all(b - a > STEP_NS // 2 for a, b in zip(times, times[1:])), f"{date}: time order")
        lo = (day_start(date) - 60) * 10**9
        require(lo <= times[0] and times[-1] <= lo + (DAY_SECONDS + 120) * 10**9, f"{date}: day window")
        gaps = [[i + 1, b - a] for i, (a, b) in enumerate(zip(times, times[1:])) if b - a > (3 * STEP_NS) // 2]
        require(ir["gaps_index_step_ns"] == gaps and ir["gap_count"] == len(gaps), f"{date}: gaps")
        stored = struct.unpack(f"<{n}Q", sample)
        require(min(stored) < max(stored), f"{date}: constant")
        require(ir["min"] == min(stored) and ir["max"] == max(stored), f"{date}: min/max")
        require(ir["distinct_count"] == len(set(stored)), f"{date}: distinct count")
        require(ir["u64_wraps"] == sum(1 for a, b in zip(stored, stored[1:]) if b < a), f"{date}: wraps")
        # Reference role from the stored payload: Doppler spread of the upper-word increment.
        nominal = [abs((b - a) - STEP_NS) <= STEP_TOL_NS for a, b in zip(times, times[1:])]
        spreads = doppler_windows([v >> 32 for v in stored], nominal)
        require(spreads and min(spreads) > MIN_DOPPLER_SPREAD, f"{date}: flat phase increment")
        require(ir["doppler_window_spread_min"] == min(spreads), f"{date}: doppler spread index")
        digest = hashlib.sha256(sample).hexdigest()
        require(ir["sha256"] == digest and digest not in seen, f"{date}: sha256")
        seen.add(digest)
        total_bytes += len(sample)
        counts.append(n)
        print(f"verified date={date} records={n} gaps={len(gaps)} dop_min={min(spreads)} pdh={nz}/{len(pdh)}")
    require(series["sample_count"] == len(idx_rows), f"manifest sample_count {series['sample_count']} != {len(idx_rows)}")
    require(series["total_size_bytes"] == total_bytes,
            f"manifest total_size_bytes {series['total_size_bytes']} != {total_bytes}")
    require(total_bytes <= 1_000_000_000, "primary output above 1 GB")
    counts.sort()
    median = counts[len(counts) // 2]
    require(sum(counts) >= 10_000 and median >= 1_000, "acceptance floor")
    print(f"verify_ok samples={len(idx_rows)} bytes={total_bytes} values={sum(counts)} median_values={median}")
    return 0


# ---------------------------------------------------------------------------
# Synthetic self-test
# ---------------------------------------------------------------------------

def synthetic_lri(date: dt.date, n: int, transponder: bool = False) -> tuple[bytes, list[int], int]:
    names = list(FIXED) + list(COND)
    var_lines = []
    for i, name in enumerate(names, 1):
        if i <= 4:
            c = f"{i}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(i, 'th')} column"
        else:
            c = "next column, if prod_flag bit set"
        var_lines += [f"    - {name}:", f"        comment: {c}"]
        if name == "prod_flag":
            var_lines += ["        flag_meanings:"] + [
                f"          - bit {b} = {COND[b]}" if b != 9 else f"          - bit 9 {COND[9]}"
                for b in range(len(COND))] + ["          - bits 12-15 = Not Defined"]
        var_lines.append("        units: x")
    hdr = "\n".join([
        "header:", "  dimensions:", f"    num_records: {n}", "  global_attributes:",
        "    history:", '      - "INPUT FILE SOFTWARE VERSION   : LRI1A<-V04.3.test"',
        f"    id: {DOI}", "    instrument: LRI", f"    license: {LICENSE_URL}", "    platform: GRACE C",
        "    processing_level: 1A", "    product_version: 04", "    source: LRI phase data from GRACE C",
        f"    time_coverage_start: {date.isoformat()}T00:00:00.03", f"    title: {TITLE}",
        "  non-standard_attributes:", "    software_version: V04.test", "  variables:", *var_lines, END_MARK,
    ])
    t = day_start(date) * 10**9 + 33_059_499
    acc = (4_100_000_000 << 32) | 140_510_350       # wraps 2^64 inside the synthetic day
    vals: list[int] = []
    rows = []
    skipped = 0
    import math
    for j in range(n):
        if j == 9000:
            t += 7 * STEP_NS                           # gap
        rate = 41_000 if transponder else 41_000 + 5_000 * math.sin(j / 900.0)
        acc = (acc + int(rate * U32) + (j * 7919 % 100_003)) % U64
        hi, lo = acc >> 32, acc & 0xFFFFFFFF
        if j % 4000 == 3999:                           # row without phase0 words
            pf, fields = "0000000000000001", ["123.5"]
            skipped += 1
        elif j % 2 == 0:
            pf, fields = "0000111111111111", ["38031325773.6", str(hi), str(lo)] + [str(hi), str(lo + 1)] * 3 + ["5200", "18", "100"]
            vals.append(acc)
        else:                                          # 2019-style layout without fftSnr/noise columns
            pf, fields = "0000000111111111", ["38031325773.6", str(hi), str(lo)] + [str(hi), str(lo + 1)] * 3
            vals.append(acc)
        q = "00000001" if j == 9000 else "00000000"
        rows.append(f"{t // 10**9} {t % 10**9} C  {pf}  {q}    " + "  ".join(fields))
        t += STEP_NS + (1 if j % 5 == 0 else 0)
    return (hdr + "\n" + "\n".join(rows) + "\n").encode("ascii"), vals, skipped


def synthetic_lhk(date: dt.date, transponder: bool = False) -> bytes:
    hdr = "\n".join(["header:", "  global_attributes:", f"    id: {DOI}", f"    license: {LICENSE_URL}",
                     "    platform: GRACE C", f"    time_coverage_start: {date.isoformat()}T00:00:00.00",
                     "    title: GRACE-FO Level-1A LRI Housekeeping Data", "  variables:", END_MARK])
    t0 = day_start(date)
    rows = []
    for k in range(300):
        rows.append(f"{t0 + k} 7829574 S C 00000000 ? {0 if transponder else 100 + k} pdh_error_max")
        rows.append(f"{t0 + k} 7829574 S C 00000000 T 3026 TMA_PMH_TEMP")
    rows.append(f"{t0 + 5} 7829574 S C 00000000 ? 0 role: {'transponder' if transponder else 'master'}")
    return (hdr + "\n" + "\n".join(rows) + "\n").encode("ascii")


def synthetic_tar(members: dict[str, bytes], bad_md5: str | None = None) -> bytes:
    buf = io.BytesIO()
    lines = []
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, body in members.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(body)
            tf.addfile(ti, io.BytesIO(body))
            md5 = hashlib.md5(body).hexdigest() if name != bad_md5 else "0" * 32
            lines.append(f"{md5}  {name}")
        ck = ("\n".join(lines) + "\n").encode()
        ti = tarfile.TarInfo("checksum")
        ti.size = len(ck)
        tf.addfile(ti, io.BytesIO(ck))
    return buf.getvalue()


def expect_fail(fn, what: str) -> None:
    try:
        fn()
    except RecipeError:
        return
    raise RecipeError(f"selftest: {what} not detected")


def selftest() -> None:
    import tempfile
    date = dt.date(2020, 2, 29)
    n = 13_000
    lri, vals, skipped = synthetic_lri(date, n)
    lhk = synthetic_lhk(date)
    names = (lhk_member(date), lri_member(date))
    members = {f"LHK1A_{date}_C_04.rpt": b"rpt\n", names[0]: lhk, f"LLT1A_{date}_Y_04.txt": b"x\n", names[1]: lri}
    with tempfile.TemporaryDirectory(prefix="lri1a_selftest_") as tmp:
        good = Path(tmp) / "good.tgz"
        good.write_bytes(synthetic_tar(members))
        kept, info = stream_tarball(good, names)
        require(kept[names[1]] == lri and kept[names[0]] == lhk and len(info["members"]) == 4, "selftest: stream")
        role = parse_lhk(kept[names[0]], date)
        check_lhk_role(role, "selftest")
        require(role["pdh_reports"] == 300 and role["role_records"] == {"role: master": 1}, "selftest: lhk stats")
        parsed = parse_lri(lri, date, min_records=1, window=1000)
        check_reference_phase(parsed, "selftest")
        require(list(parsed["values"]) == vals, "selftest: parsed values")
        require(parsed["missing_phase0_rows"] == skipped and parsed["records"] == n - skipped, "selftest: skipped rows")
        # One inserted 8-step gap plus a 2-step gap at every row lacking phase0 words.
        require(len(parsed["gaps"]) == 1 + skipped and parsed["qualflg_bit0_rows"] == 1, "selftest: gaps/qualflg")
        require(sorted(g[1] for g in parsed["gaps"])[-1] == 8 * STEP_NS, "selftest: gap length")
        require(len(parsed["prod_flag_counts"]) == 3, "selftest: prod_flag patterns")
        payload = to_le_bytes(parsed["values"])
        require(payload == struct.pack(f"<{len(vals)}Q", *vals), "selftest: LE packing")
        require(any(b < a for a, b in zip(vals, vals[1:])), "selftest: synthetic series lacks a u64 wrap")
        bodies = verify_extract(good, names)
        rederived, times, sk = verify_rederive(bodies[names[1]])
        require(rederived == payload and sk == skipped and len(times) == len(vals), "selftest: verify path differs")
        bad = Path(tmp) / "bad.tgz"
        bad.write_bytes(synthetic_tar(members, bad_md5=names[1]))
        expect_fail(lambda: stream_tarball(bad, names), "md5 mismatch (build)")
        expect_fail(lambda: verify_extract(bad, names), "md5 mismatch (verify)")
        missing = Path(tmp) / "missing.tgz"
        missing.write_bytes(synthetic_tar({k: v for k, v in members.items() if k != names[1]}))
        expect_fail(lambda: stream_tarball(missing, names), "missing LRI1A member")
    # Transponder-role detection, both on housekeeping and on the phase.
    expect_fail(lambda: check_lhk_role(lhk_role_stats(split_member(synthetic_lhk(date, True).decode())[1]), "t"),
                "transponder housekeeping")
    tlri, _, _ = synthetic_lri(date, n, transponder=True)
    expect_fail(lambda: check_reference_phase(parse_lri(tlri, date, min_records=1, window=1000), "t"),
                "flat transponder phase")
    # Structural violations.
    text = lri.decode()
    head, body = text.split(END_MARK + "\n")
    first = body.split("\n")
    expect_fail(lambda: parse_lri((head + END_MARK + "\n" + "\n".join([first[1], first[0]] + first[2:])).encode(),
                                  date, min_records=1, window=1000), "time order violation")
    expect_fail(lambda: parse_lri((head + END_MARK + "\n" + "\n".join(first[:-2]) + "\n").encode(),
                                  date, min_records=1, window=1000), "num_records mismatch")
    broken = first[0].rsplit(None, 1)[0]
    expect_fail(lambda: parse_lri((head + END_MARK + "\n" + "\n".join([broken] + first[1:])).encode(),
                                  date, min_records=1, window=1000), "token count vs prod_flag")
    expect_fail(lambda: parse_lri(lri, date + dt.timedelta(days=1), min_records=1, window=1000), "wrong-day file")
    require(day_start(dt.date(2021, 3, 1)) == 667828800, "selftest: day start")
    print("selftest_ok")


def main() -> int:
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("selftest")
    p = sub.add_parser("probe-role")
    p.add_argument("--prefix", type=Path, required=True)
    p.add_argument("--date", required=True)
    for name in ("validate-downloads", "build", "verify"):
        p = sub.add_parser(name)
        p.add_argument("--repo-root", type=Path, required=True)
        p.add_argument("--data-dir", required=True)
        p.add_argument("--sources", type=Path, required=True)
        if name == "validate-downloads":
            p.add_argument("--quarantine", action="store_true")
        if name == "verify":
            p.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.cmd == "selftest":
            selftest()
            return 0
        return {"probe-role": cmd_probe_role, "validate-downloads": cmd_validate, "build": cmd_build,
                "verify": cmd_verify}[args.cmd](args)
    except RecipeError as exc:
        print(f"FATAL: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
