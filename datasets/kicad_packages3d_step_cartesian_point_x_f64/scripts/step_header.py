"""ISO-10303-21 FILE_NAME header parsing shared by discover.py and the build.

Pure standard library. The KiCad generator rule is defined once here so the
discovery screen and the build apply exactly the same filter.
"""
import re

# KiCad's CadQuery generator scripts export through Open CASCADE (OCCT) and
# write this exact FILE_NAME triple (plus a 1970-01-01 placeholder timestamp).
KICAD_OCCT_FIELDS = {
    "author": "('KiCAD','kicad')",
    "organization": "('OCCT')",
    "preprocessor_version": "''",
    "originating_system": "'KiCAD'",
}

_FIELD_NAMES = ["name", "time_stamp", "author", "organization",
                "preprocessor_version", "originating_system", "authorisation"]
_COMMENT = re.compile(r"/\*.*?\*/", re.S)
# One Part 21 parameter: a parenthesised list (with quoted strings) or a string.
_PARAM = re.compile(r"\((?:[^()']|'(?:[^']|'')*')*\)|'(?:[^']|'')*'")


def _strip_comments(text):
    # Remove /* */ comments without touching quoted strings.
    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "'":
            j = i + 1
            while j < n:
                if text[j] == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        j += 2
                        continue
                    break
                j += 1
            out.append(text[i:j + 1])
            i = j + 1
        elif text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j < 0 else j + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def parse_file_name(head_text):
    """Return a dict of FILE_NAME fields (whitespace-normalised) or None."""
    text = _strip_comments(head_text)
    h = text.find("HEADER;")
    e = text.find("ENDSEC;", h if h >= 0 else 0)
    if h < 0 or e < 0:
        return None
    m = re.search(r"FILE_NAME\s*\(", text[h:e])
    if not m:
        return None
    body = text[h + m.end():e]
    params = _PARAM.findall(body)
    if len(params) < len(_FIELD_NAMES):
        return None
    out = {}
    for k, v in zip(_FIELD_NAMES, params):
        # Normalise whitespace outside quotes only for lists.
        if v.startswith("("):
            v = re.sub(r"\s+(?=(?:[^']*'[^']*')*[^']*$)", "", v)
        out[k] = v
    return out


def is_kicad_occt(fields):
    return fields is not None and all(fields.get(k) == v for k, v in KICAD_OCCT_FIELDS.items())
