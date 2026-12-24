"""Streaming GFA v1.0 reader for the HPRC PGGB per-chromosome graphs (pure stdlib).

Used by download.sh (validation + path inventory) and build.sh (extraction).
verify.sh does NOT import this module; it has its own zlib/byte-level parser.

Contract checked on every line:
  - H line first, 'VN:Z:1.0'.
  - S lines: 'S\t<id>\t<seq>', ids are exactly 1, 2, 3, ... in file order (odgi compact ids).
  - L lines: skipped (first byte only).
  - P lines: 'P\t<name>\t<steps>[\t<overlaps>]'; steps = comma list of '<decimal id>[+-]'.
  - any other record type is fatal (the graphs carry no W/C/J lines).
Node ids referenced by P lines must lie in [1, S count]; the range is checked at end of file
(callers receive per-path min/max to check against the final S count).
"""
import gzip
from array import array

DIGITS_COMMA = b"0123456789,"
SIGNS = b"+-"
REFERENCE_PREFIXES = ("chm13#", "grch38#")


class GfaError(ValueError):
    pass


def step_count(steps: bytes) -> int:
    return steps.count(b",") + 1


def check_step_syntax(steps: bytes) -> tuple[int, int]:
    """Cheap whole-line syntax check. Returns (n_steps, n_reverse)."""
    n = step_count(steps)
    plus = steps.count(b"+")
    minus = steps.count(b"-")
    if plus + minus != n:
        raise GfaError(f"sign count {plus}+{minus} != step count {n}")
    if steps[-1:] not in (b"+", b"-"):
        raise GfaError("last step lacks orientation sign")
    if steps.count(b"+,") + steps.count(b"-,") != n - 1:
        raise GfaError("a step separator is not preceded by an orientation sign")
    if steps.translate(None, SIGNS).translate(None, DIGITS_COMMA):
        raise GfaError("step list holds characters other than digits, ',', '+', '-'")
    if steps[:1] == b"," or b",," in steps or b",+" in steps or b",-" in steps or steps[:1] in (b"+", b"-"):
        raise GfaError("empty node id in step list")
    return n, minus


def parse_steps(steps: bytes) -> tuple[array, int]:
    """Full parse: node ids (orientation dropped) as array('I'), plus the reverse-step count."""
    n, n_rev = check_step_syntax(steps)
    ids = array("I", map(int, steps.translate(None, SIGNS).split(b",")))
    if len(ids) != n:
        raise GfaError("parsed id count differs from step count")
    return ids, n_rev


def is_reference(name: str) -> bool:
    return name.startswith(REFERENCE_PREFIXES)


def scan(path, on_path=None):
    """Stream one .gfa.gz. Calls on_path(p_ordinal, name, steps_bytes) for every P line
    (p_ordinal is 0-based in stored order). Returns a counts dict."""
    counts = {"H": 0, "S": 0, "L": 0, "P": 0, "lines": 0, "first_P_line": None, "last_S_line": None}
    names = set()
    with gzip.open(path, "rb") as fh:
        for line in fh:
            counts["lines"] += 1
            c = line[:1]
            if c == b"L":
                counts["L"] += 1
                continue
            if c == b"S":
                counts["S"] += 1
                tab = line.find(b"\t", 2)
                if line[1:2] != b"\t" or tab < 0 or int(line[2:tab]) != counts["S"]:
                    raise GfaError(f"S line {counts['S']}: id not sequential/compact")
                counts["last_S_line"] = counts["lines"]
                continue
            if line[-1:] == b"\n":
                line = line[:-1]
            if c == b"P":
                f = line.split(b"\t")
                if len(f) not in (3, 4) or not f[1] or not f[2]:
                    raise GfaError(f"malformed P line {counts['P']}")
                name = f[1].decode("ascii")
                if name in names:
                    raise GfaError(f"duplicate path name {name}")
                names.add(name)
                if counts["first_P_line"] is None:
                    counts["first_P_line"] = counts["lines"]
                if on_path is not None:
                    on_path(counts["P"], name, f[2])
                counts["P"] += 1
                continue
            if c == b"H":
                if counts["lines"] != 1 or b"VN:Z:1.0" not in line:
                    raise GfaError(f"unexpected H line: {line[:80]!r}")
                counts["H"] += 1
                continue
            if line == b"":
                raise GfaError(f"empty line {counts['lines']}")
            raise GfaError(f"unexpected record type {c!r} at line {counts['lines']}")
    if counts["H"] != 1:
        raise GfaError("missing H header line")
    return counts


def choose_stride(paths, autosomes, budget_values, min_steps):
    """paths: list of dicts with chrom, steps, is_reference, hap_ordinal (None for refs).
    Smallest K >= 1 such that the autosome selection (references + haplotype P lines with
    hap_ordinal % K == 0, each with >= min_steps steps) holds <= budget_values node ids.
    Depends only on stored order and step counts, never on node-id values."""
    auto = [p for p in paths if p["chrom"] in autosomes and p["steps"] >= min_steps]
    n_hap = max([p["hap_ordinal"] for p in auto if not p["is_reference"]] + [0]) + 2
    for k in range(1, n_hap + 1):
        total = sum(p["steps"] for p in auto if p["is_reference"] or p["hap_ordinal"] % k == 0)
        if total <= budget_values:
            return k, total
    raise GfaError("reference paths alone exceed the autosome budget")


def selected(p, k, autosomes, min_steps):
    if p["steps"] < min_steps:
        return False
    if p["chrom"] not in autosomes:
        return True  # chrY: every path with >= min_steps steps
    return p["is_reference"] or p["hap_ordinal"] % k == 0
