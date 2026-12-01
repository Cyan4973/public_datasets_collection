"""Strict parser for the NIST UR5 degradation-test RTDE logs.

Each line of a ur5testresult_*.csv file is the Python repr of a 13-tuple of
lists, e.g. "([10578.16], [j1..j6], [j1..j6], ..., [t1..t6])" with CRLF line
ends.  The group order is given by ur5testresult_header.xlsx (sheet1 columns
A..BU / sheet2 rows 2..14):

  0 ROBOT_TIME (1)                    7 ROBOT_TARGET_JOINT_ACCELERATIONS
  1 ROBOT_TARGET_JOINT_POSITIONS      8 ROBOT_TARGET_JOINT_TORQUES
  2 ROBOT_ACTUAL_JOINT_POSITIONS      9 ROBOT_JOINT_CONTROL_CURRENT
  3 ROBOT_TARGET_JOINT_VELOCITIES    10 ROBOT_CARTESIAN_COORD_TOOL (x,y,z,rx,ry,rz)
  4 ROBOT_ACTUAL_JOINT_VELOCITIES    11 ROBOT_TCP_FORCE (x,y,z,rx,ry,rz)
  5 ROBOT_TARGET_JOITN_CURRENT       12 ROBOT_JOINT_TEMP
  6 ROBOT_ACTUAL_JOINT_CURRENT

Values are Python float reprs (shortest round-trip decimal of an IEEE double),
so float(token) recovers the controller's double exactly.
"""

import math
import re

GROUP_RE = re.compile(r"\[([^\[\]]*)\]")
FULL_RE = re.compile(r"\(\s*(\[[^\[\]]*\]\s*,\s*){12}\[[^\[\]]*\]\s*\)")
NUMBER_RE = re.compile(r"-?(?:\d+\.\d*|\d*\.\d+|\d+)(?:[eE][-+]?\d+)?")
GROUP_SIZES = (1,) + (6,) * 12
POSE_GROUP = 10
WRENCH_GROUP = 11
TIME_GROUP = 0

HEADER_NAMES = {
    0: "ROBOT_TIME",
    10: "ROBOT_CARTESIAN_COORD_TOOL",
    11: "ROBOT_TCP_FORCE",
}


class RowError(ValueError):
    pass


def parse_line(line):
    """Return the 13 groups of one line as lists of floats (strict)."""
    text = line.strip()
    if not FULL_RE.fullmatch(text):
        raise RowError("line is not a 13-group tuple: %r" % text[:80])
    groups = GROUP_RE.findall(text)
    if len(groups) != 13:
        raise RowError("group count %d != 13" % len(groups))
    out = []
    for idx, (body, want) in enumerate(zip(groups, GROUP_SIZES)):
        tokens = [tok.strip() for tok in body.split(",")]
        if len(tokens) != want:
            raise RowError("group %d has %d values, expected %d" % (idx, len(tokens), want))
        vals = []
        for tok in tokens:
            if not NUMBER_RE.fullmatch(tok):
                raise RowError("group %d bad token %r" % (idx, tok))
            v = float(tok)
            if not math.isfinite(v):
                raise RowError("group %d non-finite %r" % (idx, tok))
            vals.append(v)
        out.append(vals)
    return out


def iter_rows(path):
    """Yield (line_no, groups) for every non-empty line of a run file.

    Any malformed line is fatal (RowError); the file must be ASCII text.
    """
    with open(path, "rb") as fh:
        data = fh.read()
    try:
        text = data.decode("ascii")
    except UnicodeDecodeError as exc:
        raise RowError("%s is not ASCII: %s" % (path, exc))
    lines = text.split("\n")
    for no, line in enumerate(lines, 1):
        if not line.strip():
            if no == len(lines):
                continue
            raise RowError("%s: empty line %d" % (path, no))
        try:
            yield no, parse_line(line)
        except RowError as exc:
            raise RowError("%s line %d: %s" % (path, no, exc))


def read_header_xlsx(path):
    """Return {column_letter: header_text} from sheet1 of the header workbook."""
    import zipfile
    import xml.etree.ElementTree as ET

    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(path) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.findall(ns + "si"):
                shared.append("".join(t.text or "" for t in si.iter(ns + "t")))
        root = ET.fromstring(zf.read("xl/worksheets/sheet1.xml"))
    cells = {}
    for c in root.iter(ns + "c"):
        ref = c.get("r") or ""
        m = re.fullmatch(r"([A-Z]+)1", ref)
        if not m:
            continue
        v = c.find(ns + "v")
        if v is None:
            continue
        val = v.text
        if c.get("t") == "s":
            val = shared[int(val)]
        cells[m.group(1)] = val
    return cells


def col_index(letters):
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def check_header(path):
    """Assert the header workbook names groups 0, 10 and 11 as expected.

    Column offset of group g (g >= 1) is 1 + 6*(g-1).
    """
    cells = read_header_xlsx(path)
    by_index = {col_index(k): v for k, v in cells.items()}
    if len(by_index) != 73:
        raise RowError("header has %d columns, expected 73" % len(by_index))
    if by_index[0] != "ROBOT_TIME":
        raise RowError("header column A is %r" % by_index[0])
    for group, axes in ((POSE_GROUP, ("x", "y", "z", "rx", "ry", "rz")),
                        (WRENCH_GROUP, ("x", "y", "z", "rx", "ry", "rz"))):
        base = 1 + 6 * (group - 1)
        for k, axis in enumerate(axes):
            want = "%s (%s)" % (HEADER_NAMES[group], axis)
            got = by_index[base + k]
            if got != want:
                raise RowError("header column %d is %r, expected %r" % (base + k, got, want))
    return by_index
