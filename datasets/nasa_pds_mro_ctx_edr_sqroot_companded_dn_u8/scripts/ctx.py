"""Shared helpers for the MRO CTX EDR recipe (download check and build).

verify.py deliberately does NOT import this module; it has its own parser.
Pure standard library.
"""
import csv
import hashlib
import re

DATASET_ID = "nasa_pds_mro_ctx_edr_sqroot_companded_dn_u8"
SERIES_ID = "ctx_edr_sqroot_dn_u8"
RECORD_BYTES = 5056
LINE_SAMPLES = 5056

# Keyword -> required value. "IMAGE." keys live inside OBJECT = IMAGE.
LABEL_EXPECT = {
    "PDS_VERSION_ID": "PDS3",
    "RECORD_TYPE": "FIXED_LENGTH",
    "RECORD_BYTES": "5056",
    "LABEL_RECORDS": "1",
    "^IMAGE": "2",
    "SPACECRAFT_NAME": "MARS_RECONNAISSANCE_ORBITER",
    "INSTRUMENT_ID": "CTX",
    "TARGET_NAME": "MARS",
    "DATA_SET_ID": "MRO-M-CTX-2-EDR-L0-V1.0",
    "SAMPLE_BIT_MODE_ID": "SQROOT",
    "SAMPLING_FACTOR": "1",
    "SAMPLE_FIRST_PIXEL": "0",
    "DATA_QUALITY_DESC": "OK",
    "IMAGE.LINE_SAMPLES": "5056",
    "IMAGE.LINE_PREFIX_BYTES": "0",
    "IMAGE.LINE_SUFFIX_BYTES": "0",
    "IMAGE.SAMPLE_TYPE": "UNSIGNED_INTEGER",
    "IMAGE.SAMPLE_BITS": "8",
    "IMAGE.SAMPLE_BIT_MASK": "2#11111111#",
}

# Shared deterministic exclusion rule (build and verify must agree).
MAX_MODE_SHARE = 0.80      # drop if one DN value covers >= 80% of pixels
MIN_DISTINCT = 16          # drop if fewer than 16 distinct DN values
MAX_ZERO_LINE_FRAC = 0.02  # drop if > 2% of lines are entirely zero (packet-loss fill)


def read_sources(path):
    with open(path, newline="") as fh:
        return list(csv.DictReader(fh, delimiter="\t"))


def parse_label(raw):
    """Parse a PDS3 attached label (bytes up to END) into a flat dict."""
    text = raw.decode("latin-1")
    out, obj = {}, None
    for line in text.splitlines():
        line = line.strip()
        if line == "END":
            return out
        m = re.match(r"^(\^?[A-Z0-9_:]+)\s*=\s*(.*)$", line)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip().strip('"')
        if key == "OBJECT":
            obj = val
        elif key == "END_OBJECT":
            obj = None
        else:
            out[(obj + "." + key) if obj else key] = val
    raise ValueError("label has no END statement")


def check_label(lab, product_id):
    """Return a list of problems (empty when the label meets the selection rule)."""
    bad = [f"{k}={lab.get(k)!r} (want {v!r})" for k, v in LABEL_EXPECT.items() if lab.get(k) != v]
    if lab.get("PRODUCT_ID") != product_id:
        bad.append(f"PRODUCT_ID={lab.get('PRODUCT_ID')!r}")
    try:
        lines = int(lab["IMAGE.LINES"])
        if lab.get("FILE_RECORDS") != str(lines + 1):
            bad.append("FILE_RECORDS != LINES + 1")
        if lines <= 0 or lines % 16:
            bad.append("LINES not a positive multiple of 16")
    except (KeyError, ValueError):
        bad.append("IMAGE.LINES missing")
    if not re.fullmatch(r"16#[0-9A-F]{1,8}#", lab.get("IMAGE.CHECKSUM", "")):
        bad.append("IMAGE.CHECKSUM missing")
    return bad


def label_checksum(lab):
    return int(lab["IMAGE.CHECKSUM"][3:-1], 16)


def image_slice(lab):
    """(offset, length) of the IMAGE object in the file."""
    off = (int(lab["^IMAGE"]) - 1) * int(lab["RECORD_BYTES"])
    return off, int(lab["IMAGE.LINES"]) * int(lab["IMAGE.LINE_SAMPLES"])


def file_check(path, row):
    """Full semantic check of one downloaded EDR. Returns (pixels, sha256_hex)."""
    data = open(path, "rb").read()
    if len(data) != int(row["size_bytes"]):
        raise ValueError(f"size {len(data)} != pinned {row['size_bytes']}")
    label_bytes = data[:RECORD_BYTES]
    if hashlib.sha256(label_bytes).hexdigest() != row["label_sha256"]:
        raise ValueError("label SHA-256 differs from the pinned product version")
    lab = parse_label(label_bytes)
    bad = check_label(lab, row["product_id"])
    if bad:
        raise ValueError("label check failed: " + "; ".join(bad))
    if lab["IMAGE.LINES"] != row["lines"]:
        raise ValueError("LINES differs from sources.tsv")
    off, n = image_slice(lab)
    if off + n != len(data):
        raise ValueError(f"file size {len(data)} != (^IMAGE-1+LINES)*RECORD_BYTES = {off + n}")
    pix = data[off:off + n]
    if sum(pix) & 0xFFFFFFFF != label_checksum(lab):
        raise ValueError("IMAGE CHECKSUM (byte sum mod 2^32) mismatch")
    return pix, lab, hashlib.sha256(data).hexdigest()


def exclusion_reason(pix, lines, line_samples):
    hist = [0] * 256
    for v, c in _histogram(pix).items():
        hist[v] = c
    n = len(pix)
    if max(hist) >= MAX_MODE_SHARE * n:
        return f"mode share {max(hist) / n:.3f} >= {MAX_MODE_SHARE}", hist, 0
    if sum(1 for c in hist if c) < MIN_DISTINCT:
        return "fewer than 16 distinct DN", hist, 0
    zero_line = bytes(line_samples)
    zl = sum(1 for i in range(lines) if pix[i * line_samples:(i + 1) * line_samples] == zero_line)
    if zl > MAX_ZERO_LINE_FRAC * lines:
        return f"{zl} all-zero lines > {MAX_ZERO_LINE_FRAC} of {lines}", hist, zl
    return None, hist, zl


def _histogram(pix):
    # bytes.count per value is fast in C and avoids a Python loop over 36 M pixels
    return {v: pix.count(bytes((v,))) for v in range(256)}
