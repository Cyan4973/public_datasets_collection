#!/usr/bin/env python3
"""Pure-stdlib extraction of the embedded SHELX HKLF-4 reflection list from a COD CIF.

The `_shelx_hkl_file` CIF text field holds a verbatim SHELX .hkl file:
fixed columns 3I4,2F8.2[,I4...] = h, k, l, Fo^2, sigma(Fo^2)[, batch ...].
The reflection list ends at the `0 0 0` terminator line (anything after it
up to the closing ';' is ignored, as SHELXL does).

Intensity fields are converted exactly from their decimal text to integer
units of 0.01 (no float arithmetic): "1283.77" -> 128377, "-.50" -> -50.
"""
from __future__ import annotations

import re

I_FIELD_RE = re.compile(r"^ *-?[0-9]*\.[0-9]{2}$")
INT4_RE = re.compile(r"^ *-?[0-9]+$")
SIGMA_RE = re.compile(r"^ *-?[0-9]*\.[0-9]+$")
HKLF_RE = re.compile(r"^\s*HKLF\s+(-?[0-9]+)", re.IGNORECASE)
URL_RE = re.compile(r"^#\$URL: svn://www\.crystallography\.net/cod/cif/[0-9/]+/([0-9]{7})\.cif \$$")
REV_RE = re.compile(r"^#\$Revision: ([0-9]+) \$$")
JOURNAL_RE = re.compile(r"^_journal_name_full\s+(.*)$")

INT32_MIN = -(2 ** 31)
INT32_MAX = 2 ** 31 - 1


def centi_from_field(field: str) -> int:
    """Exact 2-decimal fixed-point text -> integer count of 0.01."""
    s = field.strip()
    neg = s.startswith("-")
    if neg:
        s = s[1:]
    whole, frac = s.split(".")
    if len(frac) != 2:
        raise ValueError(f"not 2 decimals: {field!r}")
    v = int(whole or "0") * 100 + int(frac)
    return -v if neg else v


def _text_field(lines: list[str], tag_idx: int) -> tuple[int, int] | None:
    """Return [start, end) line range of the ';'-delimited text field after tag."""
    j = tag_idx + 1
    while j < len(lines) and lines[j].strip() == "":
        j += 1
    if j >= len(lines) or not lines[j].startswith(";") or lines[j][1:].strip() != "":
        return None
    start = j + 1
    k = start
    while k < len(lines) and not lines[k].startswith(";"):
        k += 1
    if k >= len(lines):
        return None
    return start, k


def parse_cif(data: bytes, expected_id: str) -> dict:
    """Parse one COD CIF. Returns dict with 'status' == 'ok' or a skip reason."""
    text = data.decode("latin-1")
    lines = [ln.rstrip("\r") for ln in text.split("\n")]
    out: dict = {"cod_id": expected_id, "status": "", "svn_revision": "", "hklf": "",
                 "reflections": 0, "blank_lines": 0, "terminated": False,
                 "ended_by_cif_tag": False}

    # COD identity header (structural validity, not a skip reason)
    url_id = None
    for ln in lines[:8]:
        m = URL_RE.match(ln)
        if m:
            url_id = m.group(1)
        m = REV_RE.match(ln)
        if m:
            out["svn_revision"] = m.group(1)
    if url_id != expected_id or f"data_{expected_id}" not in (ln.strip() for ln in lines):
        out["status"] = "invalid_cod_cif"
        return out

    journal = None
    for ln in lines:
        m = JOURNAL_RE.match(ln)
        if m:
            journal = m.group(1).strip().strip("'\"").strip()
            break
    out["journal"] = journal or ""
    if journal is None or journal.lower() != "iucrdata":
        out["status"] = "skip_not_iucrdata"
        return out

    tags = [i for i, ln in enumerate(lines) if ln.strip() == "_shelx_hkl_file"]
    if not tags:
        out["status"] = "skip_no_embedded_hkl"
        return out
    if len(tags) > 1:
        out["status"] = "skip_multiple_hkl_blocks"
        return out
    rng = _text_field(lines, tags[0])
    if rng is None:
        out["status"] = "skip_malformed_hkl_text_field"
        return out
    hs, he = rng

    # HKLF instruction: any line outside the hkl block (normally in _shelx_res_file)
    codes = set()
    for i, ln in enumerate(lines):
        if hs <= i < he:
            continue
        m = HKLF_RE.match(ln)
        if m:
            codes.add(int(m.group(1)))
    out["hklf"] = ",".join(str(c) for c in sorted(codes))
    if not codes:
        out["status"] = "skip_no_hklf_instruction"
        return out
    if codes != {4}:
        out["status"] = "skip_not_hklf4"
        return out

    values: list[int] = []
    for i in range(hs, he):
        ln = lines[i]
        if ln.strip() == "":
            out["blank_lines"] += 1
            continue
        if ln.lstrip().startswith("_"):
            # IUCr/COD tooling artifact: stray CIF data-name lines (e.g.
            # `_computing_structure_solution ...`) appended inside the text
            # field where the 0 0 0 terminator is missing. End of reflections.
            out["ended_by_cif_tag"] = True
            break
        hf, kf, lf = ln[0:4], ln[4:8], ln[8:12]
        if not (INT4_RE.match(hf) and INT4_RE.match(kf) and INT4_RE.match(lf)):
            out["status"] = "skip_bad_index_field"
            out["bad_line"] = i + 1
            return out
        if int(hf) == 0 and int(kf) == 0 and int(lf) == 0:
            # terminator; checked before the length test because some writers
            # emit a short `0 0 0 0.0 0.0` terminator line
            out["terminated"] = True
            break
        if len(ln) < 28:
            out["status"] = "skip_short_line"
            out["bad_line"] = i + 1
            return out
        ifld, sf = ln[12:20], ln[20:28]
        if not I_FIELD_RE.match(ifld):
            out["status"] = "skip_intensity_not_f8_2"
            out["bad_line"] = i + 1
            return out
        if not SIGMA_RE.match(sf):
            out["status"] = "skip_bad_sigma_field"
            out["bad_line"] = i + 1
            return out
        v = centi_from_field(ifld)
        if not (INT32_MIN <= v <= INT32_MAX):
            out["status"] = "skip_int32_overflow"
            return out
        values.append(v)
    out["reflections"] = len(values)
    out["values"] = values
    out["status"] = "ok"
    return out
