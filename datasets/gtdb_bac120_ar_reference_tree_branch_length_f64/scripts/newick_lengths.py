"""Pure-stdlib Newick branch-length tokenizer for GTDB reference trees.

The tokenizer walks a Newick string once and returns every branch-length
token (the text after a ':' that is *outside* any quoted label or bracket
comment) in traversal order, together with structural counts that let the
caller prove every non-root node carries exactly one branch length.

Rules implemented:
- Single-quoted labels ('100.0:g__UBA2187', 'it''s') are skipped whole;
  a doubled quote inside a quoted label is a literal quote (Newick standard).
  Colons inside quotes are never branch-length separators.
- [bracket comments] outside quotes are skipped.
- Unquoted labels (genome ids, bootstrap supports such as 99.0, root labels
  such as d__Archaea) are skipped.
- A branch length is the maximal run of characters after ':' up to the next
  structural delimiter , ) ( ; [ or whitespace.
- Node accounting: every '(' opens one internal node; a leaf is counted at
  each '(' or ',' whose next significant character is not '('. The tree must
  close with ';' at depth 0, contain exactly one root, and the number of
  branch lengths must equal nodes - 1 (root excluded, every other node has
  one). A ':' directly on the root (after the final ')' and label) is fatal.
"""
from __future__ import annotations

import math

DELIMS = set(",();[")
WS = set(" \t\r\n")


class NewickError(ValueError):
    pass


def tokenize(text: str):
    """Return (tokens, info) where tokens are branch-length strings in order."""
    tokens: list[str] = []
    n = len(text)
    i = 0
    depth = 0
    internal = 0
    leaves = 0
    closed = False
    root_has_length = False
    expect_node = True  # at start / after '(' or ',' a node begins
    while i < n:
        c = text[i]
        if closed:
            if c in WS:
                i += 1
                continue
            raise NewickError(f"trailing content after ';' at offset {i}")
        if c == "'":
            j = i + 1
            while True:
                k = text.find("'", j)
                if k < 0:
                    raise NewickError(f"unterminated quoted label at offset {i}")
                if k + 1 < n and text[k + 1] == "'":
                    j = k + 2
                    continue
                i = k + 1
                break
            if expect_node:
                leaves += 1
                expect_node = False
            continue
        if c == "[":
            k = text.find("]", i + 1)
            if k < 0:
                raise NewickError(f"unterminated comment at offset {i}")
            i = k + 1
            continue
        if c in WS:
            i += 1
            continue
        if c == "(":
            if not expect_node:
                raise NewickError(f"unexpected '(' at offset {i}")
            depth += 1
            internal += 1
            i += 1
            expect_node = True
            continue
        if c == ",":
            if depth == 0:
                raise NewickError(f"',' at depth 0 at offset {i}")
            if expect_node:
                raise NewickError(f"empty node before ',' at offset {i}")
            i += 1
            expect_node = True
            continue
        if c == ")":
            if expect_node:
                raise NewickError(f"empty node before ')' at offset {i}")
            depth -= 1
            if depth < 0:
                raise NewickError(f"unbalanced ')' at offset {i}")
            i += 1
            continue
        if c == ";":
            if depth != 0 or expect_node:
                raise NewickError(f"';' at depth {depth} at offset {i}")
            closed = True
            i += 1
            continue
        if c == ":":
            if expect_node:
                raise NewickError(f"':' with no node at offset {i}")
            j = i + 1
            while j < n and text[j] not in DELIMS and text[j] not in WS and text[j] not in ":'":
                j += 1
            tok = text[i + 1 : j]
            if not tok:
                raise NewickError(f"empty branch length at offset {i}")
            if depth == 0:
                root_has_length = True
            tokens.append(tok)
            i = j
            continue
        # unquoted label run (leaf name, support value, root label)
        j = i
        while j < n and text[j] not in DELIMS and text[j] not in WS and text[j] not in ":'":
            j += 1
        if expect_node:
            leaves += 1
            expect_node = False
        i = j
    if not closed:
        raise NewickError("tree does not terminate with ';'")
    if root_has_length:
        raise NewickError("root carries a branch length")
    nodes = internal + leaves
    if len(tokens) != nodes - 1:
        raise NewickError(
            f"branch-length count {len(tokens)} != nodes-1 ({nodes - 1}); "
            f"internal={internal} leaves={leaves}"
        )
    return tokens, {"internal_nodes": internal, "leaves": leaves, "edges": len(tokens)}


def parse_values(tokens):
    """float() each token; reject non-finite and negative values."""
    out = []
    for t in tokens:
        try:
            v = float(t)
        except ValueError:
            raise NewickError(f"non-numeric branch length {t!r}") from None
        if not math.isfinite(v) or v < 0.0:
            raise NewickError(f"invalid branch length {t!r}")
        out.append(v)
    return out


LATTICE_STEP = 1e-5
LATTICE_REL_TOL = 1e-6


def on_lattice(v: float) -> bool:
    if v == 0.0:
        return True
    k = round(v / LATTICE_STEP)
    return abs(v - k * LATTICE_STEP) <= LATTICE_REL_TOL * abs(v)


def lattice_fraction(values) -> float:
    if not values:
        return 0.0
    return sum(1 for v in values if on_lattice(v)) / len(values)


def repr_roundtrip_ok(tok: str, v: float) -> bool:
    """True when the source token is exactly the shortest repr of the double."""
    return repr(v) == tok


def _selftest() -> None:
    t = (
        "((A:0.1,'B x':0.00055)'100.0:s__Foo bar; g__X':0.0008500000000000001,"
        "(C:0.0,'it''s:q':1e-05)99.0:0.25[comment:9],D:2.43)'d__Archaea';\n"
    )
    toks, info = tokenize(t)
    assert toks == ["0.1", "0.00055", "0.0008500000000000001", "0.0", "1e-05", "0.25", "2.43"], toks
    assert info == {"internal_nodes": 3, "leaves": 5, "edges": 7}, info
    vals = parse_values(toks)
    assert vals[2] == 0.0008500000000000001 and vals[2] != 0.00085
    assert all(on_lattice(v) for v in vals)
    assert not on_lattice(0.0636187)
    assert repr_roundtrip_ok("0.0008500000000000001", vals[2])
    assert repr_roundtrip_ok("1e-05", vals[4])
    assert not repr_roundtrip_ok("0.10", 0.1)
    # root label unquoted, no root length
    toks, info = tokenize("(A:1,B:2)d__Bacteria;")
    assert toks == ["1", "2"] and info["edges"] == 2
    for bad in ("(A:1,B:2):0.5;", "(A:1,B)x;", "(A:1,B:2", "(A:1,'B:2);", "(A:1,B:2);x"):
        try:
            tokenize(bad)
        except NewickError:
            pass
        else:
            raise AssertionError(f"accepted malformed tree {bad!r}")
    print("newick_lengths selftest ok")


if __name__ == "__main__":
    _selftest()
