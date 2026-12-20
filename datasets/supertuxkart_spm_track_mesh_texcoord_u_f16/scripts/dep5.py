"""Minimal Debian DEP-5 (machine-readable copyright format 1.0) reader.

Used to decide which license governs each .spm mesh inside the STK asset zip.

Rules (documented in the recipe README):
  * paragraphs are separated by blank lines; a field is ``Name: value`` and
    continuation lines start with a space or a tab;
  * the first paragraph is the header; its ``License:`` synopsis (first line)
    is the package-level license and is used only as the fallback for files
    that no ``Files:`` paragraph matches;
  * a ``Files:`` paragraph lists whitespace-separated glob patterns relative to
    the directory of licenses.txt (``*`` matches any run of characters,
    ``?`` one character, as in DEP-5); empty ``Files:`` matches nothing;
  * the LAST matching ``Files:`` paragraph wins (DEP-5 semantics);
  * the license synopsis is classified by ``classify``: only CC BY-SA, CC BY,
    CC0 and public-domain statements are permitted; anything mentioning GPL,
    MIT, zlib, "Various", "NA", a question mark, or the ambiguous "CC-SA"
    is rejected (dual GPL/CC statements are rejected too, conservatively).
"""
import re

_REJECT = re.compile(r"gpl|\bmit\b|zlib|various|^na$|\?|cc-sa\b|creative commons - share alike", re.I)
_ACCEPT = re.compile(r"cc[- ]?by(?:-sa)?\b|cc[- ]?0\b|cc0|public[- ]domain|creative commons attribution", re.I)


def parse(text):
    paras, cur, last = [], [], None
    for raw in text.splitlines():
        line = raw.rstrip("\r\n")
        if not line.strip():
            if cur:
                paras.append(cur)
            cur, last = [], None
            continue
        if line[0] in " \t":
            if last is not None:
                last[1].append(line.strip())
            continue
        m = re.match(r"^([A-Za-z][A-Za-z0-9-]*):(.*)$", line)
        if not m:
            # Not a field line (stray prose); ignore it but keep paragraph.
            last = None
            continue
        last = [m.group(1).lower(), [m.group(2).strip()]]
        cur.append(last)
    if cur:
        paras.append(cur)
    out = []
    for p in paras:
        d = {}
        for name, vals in p:
            if name not in d:  # first occurrence of a field wins
                d[name] = vals
        out.append(d)
    return out


def synopsis(vals):
    return re.sub(r"\s+", " ", vals[0]).strip() if vals else ""


def classify(lic):
    s = lic.strip()
    if not s:
        return False
    if _REJECT.search(s):
        return False
    return bool(_ACCEPT.search(s))


def _glob_re(pat):
    out = []
    for ch in pat:
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        else:
            out.append(re.escape(ch))
    return re.compile("^" + "".join(out) + "$")


def governing(paras, relpath):
    """Return (license_synopsis, source, paragraph) for relpath, or (None, 'unmatched', None).

    source is 'files' (a Files: paragraph matched) or 'header' (fallback).
    """
    hit = None
    for p in paras[1:]:
        if "files" not in p:
            continue
        pats = " ".join(p["files"]).split()
        for pat in pats:
            if _glob_re(pat).match(relpath):
                hit = p
                break
    if hit is not None:
        return synopsis(hit.get("license", [])), "files", hit
    if paras and "license" in paras[0]:
        return synopsis(paras[0]["license"]), "header", paras[0]
    return None, "unmatched", None


def selftest():
    t = (
        "Format: https://debian.org/doc/packaging-manuals/copyright-format/1.0/\n"
        "Upstream-Name: Demo\nLicense: CC-BY-SA 4.0\n\n"
        "Files:\n *\n *.spm\nCopyright: A\nLicense: CC-BY-SA 3.0\n\n"
        "Files: road?.spm\nLicense: GPL 2.0\n full text\n line\n\n"
        "Files:\nLicense: CC0\n"
    )
    ps = parse(t)
    assert len(ps) == 4, ps
    assert governing(ps, "track.spm")[0] == "CC-BY-SA 3.0"
    assert governing(ps, "road1.spm")[0] == "GPL 2.0"
    assert governing(ps, "sub/x.spm")[0] == "CC-BY-SA 3.0"
    ps2 = parse("Format: x\nLicense: CC0\n\nFiles: *.xml\nLicense: GPL\n")
    assert governing(ps2, "a.spm") == ("CC0", "header", ps2[0])
    assert governing(parse("Format: x\n\nFiles: *.png\nLicense: CC0\n"), "a.spm")[1] == "unmatched"
    good = ["CC-BY-SA 4.0", "CC-BY-SA-3.0", "CC BY-SA 3.0", "CC-BY-SA v3.0", "CC0", "CC 0", "CC-0",
            "public-domain", "Public Domain", "CC-BY 3.0", "CC-BY-3.0",
            "Creative Commons Attribution 4.0 International and Creative Commons Attribution 3.0 Unported."]
    bad = ["GPL", "GPL 2.0", "Various", "NA", "MIT", "CC-BY 3.0 (?)", "CC-SA v3.0", "zlib GPL 2.0 CC-BY 3.0",
           "Dual-licensed under both GPL and CC-BY-SA", "GNU GPL v3", "", "CC-SA. (Creative Commons - Share Alike)"]
    for g in good:
        assert classify(g), g
    for b in bad:
        assert not classify(b), b
    return True


if __name__ == "__main__":
    selftest()
    print("dep5 selftest ok")
