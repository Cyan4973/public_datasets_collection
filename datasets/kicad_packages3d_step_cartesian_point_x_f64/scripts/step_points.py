"""Build-side ISO-10303-21 DATA-section parser (pure standard library).

Splits the DATA section into whole entity instances (up to the terminating
';' outside quoted strings, so multi-line entities are handled), removes
insignificant whitespace outside strings, and extracts simple
CARTESIAN_POINT instances and the length unit. verify.py uses its own,
independent character-level scanner.
"""
import math
import re

_CP = re.compile(r"#(\d+)=CARTESIAN_POINT\('(?:[^']|'')*',\(([^()]*)\)\)")
_REAL = re.compile(r"[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[Ee][+-]?\d+)?")


def split_entities(data):
    """Yield entity texts (without the trailing ';') with whitespace outside
    strings removed."""
    buf = []
    i, n = 0, len(data)
    start = 0
    in_str = False
    while i < n:
        c = data[i]
        if in_str:
            if c == "'":
                if i + 1 < n and data[i + 1] == "'":
                    i += 2
                    continue
                in_str = False
            i += 1
            continue
        if c == "'":
            in_str = True
        elif c == "/" and data.startswith("/*", i):
            j = data.find("*/", i + 2)
            buf.append(data[start:i])
            i = n if j < 0 else j + 2
            start = i
            continue
        elif c == ";":
            buf.append(data[start:i])
            yield _squeeze("".join(buf))
            buf = []
            start = i + 1
        i += 1
    tail = _squeeze("".join(buf) + data[start:])
    if tail:
        yield tail


def _squeeze(s):
    if "'" not in s:
        return "".join(s.split())
    out = []
    parts = re.split(r"('(?:[^']|'')*')", s)
    for k, p in enumerate(parts):
        out.append(p if k % 2 else "".join(p.split()))
    return "".join(out)


def data_section(text):
    m = re.search(r"\bDATA\s*;", text)
    if not m:
        return None
    e = text.rfind("ENDSEC;")
    if e < m.end():
        return None
    return text[m.end():e]


class StepError(Exception):
    pass


def parse_model(text):
    """Return (points, length_unit_ok, n_cp_tokens) where points is a list of
    (x, y, z) float tuples in file entity order. Raises StepError on any
    malformed or non-simple CARTESIAN_POINT."""
    data = data_section(text)
    if data is None:
        raise StepError("no DATA section")
    points = []
    units = []
    for ent in split_entities(data):
        if "CARTESIAN_POINT" in ent:
            m = _CP.fullmatch(ent)
            if not m:
                raise StepError(f"non-simple CARTESIAN_POINT: {ent[:120]}")
            toks = m.group(2).split(",")
            if len(toks) != 3 or not all(_REAL.fullmatch(t) for t in toks):
                raise StepError(f"bad coordinates: {ent[:120]}")
            p = tuple(float(t) for t in toks)
            if not all(math.isfinite(v) for v in p):
                raise StepError("non-finite coordinate")
            points.append(p)
        if "LENGTH_UNIT()" in ent:
            units.append(ent)
    unit_ok = bool(units) and all("SI_UNIT(.MILLI.,.METRE.)" in u for u in units)
    # Cross-check: raw keyword count outside /* */ comments.
    return points, unit_ok, len(re.findall(r"CARTESIAN_POINT", re.sub(r"/\*.*?\*/", "", data, flags=re.S)))
