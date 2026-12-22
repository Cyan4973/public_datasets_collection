#!/usr/bin/env python3
"""PDB-REDO final-model per-atom B_iso_or_equiv -> uint16 centi-A^2.

Subcommands
  check-json <data.json> <pdb_id>   validate a PDB-REDO data.json; print
                                    "BREFTYPE<TAB>DOTLS<TAB>RESOLUTION<TAB>VERSION"
                                    exit 0 ok, 2 malformed
  validate-cif <file> <pdb_id>      validate a raw (uncompressed) <id>_final.cif
                                    exit 0 ok, 2 malformed (refetch), 4 well-formed
                                    but outside the value policy (exclude, no refetch)
  build --repo-root R --data-dir D --manifest M
  selftest                          parser self-test on synthetic mmCIF text

Value policy (shared with verify_bfactor.py):
  * only the first data block's _atom_site loop is read;
  * every row must have pdbx_PDB_model_num == "1" (otherwise policy exclusion);
  * rows whose type_symbol is H or D are dropped (riding hydrogens copy the
    parent B); all other rows (ATOM and HETATM: protein, nucleic acid,
    ligands, ions, waters, alternate conformers) are kept in file order;
  * B_iso_or_equiv text must match ^[0-9]{1,3}\\.[0-9]{2}$, value > 0 and
    <= 655.35; it is converted exactly as int(text without '.') (no floats).
"""
import gzip
import hashlib
import math
from collections import Counter
import json
import os
import re
import struct
import sys
from array import array

DATASET_ID = "pdbredo_xray_final_model_atom_bfactor_centi_u16"
SERIES_ID = "atom_b_iso_or_equiv_centi_u16"
B_RE = re.compile(r"^[0-9]{1,3}\.[0-9]{2}$")
ALLOWED_STRIDES = (25, 50)
POP_SHA256 = "e17739007e5351f8c443b6d87c0dba1771fcb77161d8b5a283a3aaf4471b20d3"
POP_COUNT = 81905


class Malformed(Exception):
    pass


class Policy(Exception):
    pass


def tokenize(line):
    """mmCIF whitespace tokenizer with '...' / "..." quoting.

    A quote closes only when followed by whitespace or end of line, so
    tokens like O5' or "C1'" are handled.
    """
    if '"' not in line and "'" not in line:
        return line.split()
    out = []
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c in " \t\r\n":
            i += 1
            continue
        if c in "'\"":
            j = i + 1
            while True:
                j = line.find(c, j)
                if j < 0:
                    raise Malformed("unterminated quote: %r" % line[:80])
                if j + 1 >= n or line[j + 1] in " \t\r\n":
                    break
                j += 1
            out.append(line[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and line[j] not in " \t\r\n":
                j += 1
            out.append(line[i:j])
            i = j
    return out


def parse_atom_site(lines, pdb_id=None, kept_rows=None):
    """Return (values array('H'), stats dict). Raises Malformed / Policy.

    If kept_rows is a list, (atom_site.id, group_PDB) of every kept row is
    appended to it, aligned with the returned values.
    """
    it = iter(lines)
    first = None
    for line in it:
        if line.strip():
            first = line.strip()
            break
    if first is None or not first.lower().startswith("data_"):
        raise Malformed("no data_ block header")
    if pdb_id is not None and first[5:].strip().lower() != pdb_id.lower():
        raise Malformed("data block %r does not name entry %s" % (first, pdb_id))
    in_text = False
    pending_loop = False
    header = None
    for line in it:
        if in_text:
            if line.startswith(";"):
                in_text = False
            continue
        if line.startswith(";"):
            in_text = True
            continue
        s = line.strip()
        if s.lower().startswith("data_"):
            break
        if s == "loop_":
            pending_loop = True
            continue
        if pending_loop and s.startswith("_atom_site."):
            header = [s.split()[0]]
            break
        if s and not s.startswith("#"):
            pending_loop = False
    if header is None:
        raise Malformed("no _atom_site loop")
    rows_tokens = []
    for line in it:
        s = line.strip()
        if s.startswith("_atom_site."):
            header.append(s.split()[0])
            continue
        if line.startswith(";"):
            raise Malformed("text field inside _atom_site loop")
        if not s:
            continue
        if s.startswith("#") or s.startswith("_") or s == "loop_" or s.lower().startswith("data_"):
            break
        rows_tokens.extend(tokenize(line))
    cols = {name: k for k, name in enumerate(header)}
    for need in ("_atom_site.type_symbol", "_atom_site.B_iso_or_equiv",
                 "_atom_site.pdbx_PDB_model_num", "_atom_site.group_PDB"):
        if need not in cols:
            raise Malformed("missing column %s" % need)
    ncol = len(header)
    if not rows_tokens or len(rows_tokens) % ncol:
        raise Malformed("token count %d not a multiple of %d columns" % (len(rows_tokens), ncol))
    ib = cols["_atom_site.B_iso_or_equiv"]
    it_ = cols["_atom_site.type_symbol"]
    im = cols["_atom_site.pdbx_PDB_model_num"]
    ig = cols["_atom_site.group_PDB"]
    ia = cols.get("_atom_site.label_alt_id")
    iid = cols.get("_atom_site.id")
    if kept_rows is not None and iid is None:
        raise Malformed("missing column _atom_site.id")
    vals = array("H")
    n_rows = n_h = n_alt = n_het = n_water = 0
    icomp = cols.get("_atom_site.label_comp_id")
    for r in range(0, len(rows_tokens), ncol):
        row = rows_tokens[r:r + ncol]
        n_rows += 1
        if row[ig] not in ("ATOM", "HETATM"):
            raise Malformed("group_PDB %r" % row[ig])
        if row[im] != "1":
            raise Policy("model number %r (only model 1 is accepted)" % row[im])
        if row[it_].upper() in ("H", "D"):
            n_h += 1
            continue
        b = row[ib]
        if not B_RE.match(b):
            raise Policy("B_iso_or_equiv text %r not on the 2-decimal lattice" % b)
        v = int(b.replace(".", ""))
        if v <= 0 or v > 65535:
            raise Policy("B_iso_or_equiv %s out of (0, 655.35]" % b)
        vals.append(v)
        if kept_rows is not None:
            kept_rows.append((row[iid], row[ig]))
        if ia is not None and row[ia] not in (".", "?"):
            n_alt += 1
        if row[ig] == "HETATM":
            n_het += 1
            if icomp is not None and row[icomp] == "HOH":
                n_water += 1
    if not vals:
        raise Policy("no non-hydrogen atoms")
    stats = {"atom_site_rows": n_rows, "hydrogen_rows_dropped": n_h,
             "kept_alt_conformer_atoms": n_alt, "kept_hetatm_atoms": n_het,
             "kept_water_atoms": n_water}
    return vals, stats


ANISO_PREFIX = "_atom_site_anisotrop."
EIGHT_PI2_3 = 8.0 * math.pi ** 2 / 3.0
TLS_BEQ_TOL = 0.02  # A^2; B is printed to 0.01, U to ~6 significant digits


def parse_anisotrop(lines):
    """Return {id: (U11, U22, U33)} of the first data block's
    _atom_site_anisotrop loop, or None if the block has no such loop.

    Uses the same ;-text-field-aware state machine and tokenizer as
    parse_atom_site. Raises Malformed on a broken loop.
    """
    in_text = False
    pending_loop = False
    header = None
    seen_block = False
    it = iter(lines)
    for line in it:
        if in_text:
            if line.startswith(";"):
                in_text = False
            continue
        if line.startswith(";"):
            in_text = True
            continue
        s = line.strip()
        if s.lower().startswith("data_"):
            if seen_block:
                break
            seen_block = True
            continue
        if s == "loop_":
            pending_loop = True
            continue
        if pending_loop and s.startswith(ANISO_PREFIX):
            header = [s.split()[0]]
            break
        if s and not s.startswith("#"):
            pending_loop = False
    if header is None:
        return None
    toks = []
    for line in it:
        s = line.strip()
        if s.startswith(ANISO_PREFIX):
            header.append(s.split()[0])
            continue
        if line.startswith(";"):
            raise Malformed("text field inside _atom_site_anisotrop loop")
        if not s:
            continue
        if s.startswith("#") or s.startswith("_") or s == "loop_" or s.lower().startswith("data_"):
            break
        toks.extend(tokenize(line))
    cols = {name: k for k, name in enumerate(header)}
    need = [ANISO_PREFIX + "id"] + [ANISO_PREFIX + "U[%d][%d]" % (k, k) for k in (1, 2, 3)]
    for nm in need:
        if nm not in cols:
            raise Malformed("missing column %s" % nm)
    ncol = len(header)
    if len(toks) % ncol:
        raise Malformed("anisotrop token count %d not a multiple of %d" % (len(toks), ncol))
    i0, i1, i2, i3 = (cols[nm] for nm in need)
    out = {}
    for r in range(0, len(toks), ncol):
        row = toks[r:r + ncol]
        if row[i0] in out:
            raise Malformed("duplicate anisotrop id %r" % row[i0])
        try:
            out[row[i0]] = (float(row[i1]), float(row[i2]), float(row[i3]))
        except ValueError:
            raise Malformed("non-numeric anisotrop U in row %r" % row[i0])
    return out


def tls_total_b_check(vals, kept_rows, aniso):
    """TLS entries: B_iso_or_equiv is the total B only if every kept polymer
    (group_PDB ATOM) row has an anisotrop row with the same id, and every
    matched row satisfies |8*pi^2/3*(U11+U22+U33) - B| <= 0.02 A^2.

    Returns (passes, info dict).
    """
    n_aniso = 0 if aniso is None else len(aniso)
    polymer = uncovered = matched = mismatch = 0
    worst = 0.0
    for v, (aid, grp) in zip(vals, kept_rows):
        u = aniso.get(aid) if aniso else None
        if grp == "ATOM":
            polymer += 1
            if u is None:
                uncovered += 1
        if u is not None:
            matched += 1
            d = abs(EIGHT_PI2_3 * (u[0] + u[1] + u[2]) - v / 100.0)
            if d > worst:
                worst = d
            if d > TLS_BEQ_TOL:
                mismatch += 1
    info = {"anisotrop_rows": n_aniso, "polymer_atoms": polymer,
            "polymer_atoms_without_anisotrop": uncovered,
            "anisotrop_matched_atoms": matched, "beq_mismatch_atoms": mismatch,
            "max_abs_beq_diff": round(worst, 4)}
    return (uncovered == 0 and mismatch == 0 and polymer > 0), info


def read_text_lines(path):
    if path.endswith(".gz"):
        with gzip.open(path, "rt", encoding="ascii", errors="strict", newline="") as fh:
            return fh.read().splitlines()
    with open(path, "r", encoding="ascii", errors="strict", newline="") as fh:
        return fh.read().splitlines()


def cmd_check_json(path, pdb_id):
    try:
        with open(path, "rb") as fh:
            d = json.loads(fh.read().decode("utf-8"))
        p = d["properties"]
        if str(d.get("pdbid", "")).lower() != pdb_id.lower():
            raise ValueError("pdbid %r" % d.get("pdbid"))
        if p.get("EXPTYP") != "X-ray":
            raise ValueError("EXPTYP %r" % p.get("EXPTYP"))
        bt = p.get("BREFTYPE")
        if not isinstance(bt, str) or not bt:
            raise ValueError("BREFTYPE %r" % bt)
        print("%s\t%s\t%s\t%s" % (bt, p.get("DOTLS"), p.get("RESOLUTION"), p.get("VERSION")))
        return 0
    except Exception as e:  # noqa: BLE001
        print("malformed data.json: %s" % e, file=sys.stderr)
        return 2


def cmd_validate_cif(path, pdb_id):
    try:
        lines = read_text_lines(path)
    except (UnicodeDecodeError, OSError, EOFError) as e:
        print("not ascii text: %s" % e, file=sys.stderr)
        return 2
    try:
        vals, st = parse_atom_site(lines, pdb_id)
    except Malformed as e:
        print("malformed: %s" % e, file=sys.stderr)
        return 2
    except Policy as e:
        print("policy: %s" % e, file=sys.stderr)
        return 4
    print("atoms_kept=%d rows=%d h_dropped=%d min=%d max=%d" % (
        len(vals), st["atom_site_rows"], st["hydrogen_rows_dropped"], min(vals), max(vals)))
    return 0


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def read_selection(sel_path):
    with open(sel_path) as fh:
        lines = fh.read().splitlines()
    meta = lines[0]
    m = re.match(r"^# stride=(\d+) population_sha256=([0-9a-f]{64})$", meta)
    if not m:
        raise SystemExit("selection.tsv: bad header %r" % meta)
    stride = int(m.group(1))
    if stride not in ALLOWED_STRIDES or m.group(2) != POP_SHA256:
        raise SystemExit("selection.tsv: stride %d / population hash not accepted" % stride)
    cols = lines[1].split("\t")
    rows = [dict(zip(cols, l.split("\t"))) for l in lines[2:] if l]
    return stride, rows


def load_population(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    if hashlib.sha256(raw).hexdigest() != POP_SHA256:
        raise SystemExit("population_ids.txt sha256 mismatch")
    ids = raw.decode().split()
    if len(ids) != POP_COUNT:
        raise SystemExit("population count mismatch")
    return ids


TLS_REASON = "tls_b_not_total (residual-only or incomplete anisotrop coverage)"


def cmd_build(repo_root, data_dir, population):
    base = os.path.join(repo_root, data_dir)
    dl = os.path.join(base, "downloads", DATASET_ID)
    out_dir = os.path.join(base, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(base, "index", DATASET_ID)
    filt_dir = os.path.join(base, "filtered", DATASET_ID)
    for d in (out_dir, idx_dir, filt_dir):
        os.makedirs(d, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".u16"):
            os.remove(os.path.join(out_dir, f))
    ids = load_population(population)
    stride, rows = read_selection(os.path.join(dl, "selection.tsv"))
    expected = ids[0::stride]
    if [r["pdb_id"] for r in rows] != expected:
        raise SystemExit("selection.tsv does not list population[0::%d] in order" % stride)
    index_rows = []
    counts = {}
    excluded = []
    for r in rows:
        st = r["status"]
        counts[st] = counts.get(st, 0) + 1
        if st != "ok":
            continue
        pid = r["pdb_id"]
        gz = os.path.join(dl, "cif", pid + "_final.cif.gz")
        if sha256_file(gz) != r["gz_sha256"]:
            raise SystemExit("%s: stored gzip sha256 differs from selection.tsv" % pid)
        with gzip.open(gz, "rb") as fh:
            raw = fh.read()
        if hashlib.sha256(raw).hexdigest() != r["cif_sha256"] or len(raw) != int(r["cif_bytes"]):
            raise SystemExit("%s: decompressed cif differs from the recorded upstream sha256/size" % pid)
        lines = raw.decode("ascii").splitlines()
        kept_rows = []
        try:
            vals, stt = parse_atom_site(lines, pid, kept_rows)
            aniso = parse_anisotrop(lines)
        except (Malformed, Policy) as e:
            # download.sh already validated; a failure here is a recipe bug.
            raise SystemExit("%s: %s" % (pid, e))
        tls_ok, tinfo = tls_total_b_check(vals, kept_rows, aniso)
        if r["dotls"] == "True" and not tls_ok:
            # Older PDB-REDO cif files of TLS entries carry the residual B
            # (TLS part subtracted) in B_iso_or_equiv: a different quantity.
            ex = {"pdb_id": pid, "reason": TLS_REASON, "pdbredo_version": r["version"]}
            ex.update(tinfo)
            excluded.append(ex)
            continue
        if len(set(vals)) < 2:
            excluded.append({"pdb_id": pid, "reason": "fewer than 2 distinct values"})
            continue
        top = max(Counter(vals).values())
        if 2 * top >= len(vals):
            # Refinement collapsed onto one value (in practice the Refmac B
            # floor 2.00 A^2) for at least half the atoms: degenerate model.
            excluded.append({"pdb_id": pid, "reason": "single value covers >= 50%% of atoms (%d/%d)" % (top, len(vals))})
            continue
        if sys.byteorder != "little":
            vals.byteswap()
        data = vals.tobytes()
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, pid + ".u16")
        with open(os.path.join(base, rel), "wb") as fh:
            fh.write(data)
        index_rows.append({
            "dataset_id": DATASET_ID, "series_id": SERIES_ID, "sample_path": rel,
            "numeric_kind": "uint", "bit_width": 16, "endianness": "little",
            "element_size_bytes": 2, "sample_size_bytes": len(data),
            "value_count": len(vals), "min": min(vals), "max": max(vals),
            "sha256": hashlib.sha256(data).hexdigest(), "pdb_id": pid,
            "source_cif_sha256": r["cif_sha256"], "pdbredo_breftype": r["breftype"],
            "pdbredo_tls": r["dotls"], "pdbredo_resolution": r["resolution"],
            "pdbredo_version": r["version"],
            "atom_site_rows": stt["atom_site_rows"],
            "hydrogen_rows_dropped": stt["hydrogen_rows_dropped"],
            "kept_alt_conformer_atoms": stt["kept_alt_conformer_atoms"],
            "kept_water_atoms": stt["kept_water_atoms"],
            "anisotrop_rows": tinfo["anisotrop_rows"],
            "polymer_atoms": tinfo["polymer_atoms"],
        })
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for row in index_rows:
            fh.write(json.dumps(row, sort_keys=True) + "\n")
    vc = sorted(r["value_count"] for r in index_rows)
    summary = {
        "stride": stride, "selected": len(rows), "status_counts": counts,
        "build_excluded": excluded, "samples": len(index_rows),
        "values": sum(vc), "bytes": 2 * sum(vc),
        "median_values": vc[len(vc) // 2] if vc else 0,
        "min_values": vc[0] if vc else 0,
        "samples_below_1000_values": sum(1 for v in vc if v < 1000),
        "hydrogen_rows_dropped": sum(r["hydrogen_rows_dropped"] for r in index_rows),
        "tls_samples": sum(1 for r in index_rows if r["pdbredo_tls"] == "True"),
        "ok_tls_entries": sum(1 for r in rows if r["status"] == "ok" and r["dotls"] == "True"),
        "excluded_tls_b_not_total": sum(1 for e in excluded if e["reason"] == TLS_REASON),
        "excluded_tls_b_no_anisotrop_loop": sum(1 for e in excluded if e["reason"] == TLS_REASON and e["anisotrop_rows"] == 0),
        "excluded_degenerate": sum(1 for e in excluded if e["reason"] != TLS_REASON),
    }
    with open(os.path.join(filt_dir, "build_stats.json"), "w") as fh:
        json.dump(summary, fh, indent=1, sort_keys=True)
    print(json.dumps(summary, sort_keys=True))
    if not index_rows:
        raise SystemExit("no samples built")
    return 0


SYN = """data_9xyz
#
_refine.details
;
loop_
_atom_site.fake 1
;
loop_
_atom_site_anisotrop.id
_atom_site_anisotrop.U[1][1]
1 0.5
#
loop_
_atom_site.id
_atom_site.group_PDB
_atom_site.type_symbol
_atom_site.label_atom_id
_atom_site.label_alt_id
_atom_site.label_comp_id
_atom_site.B_iso_or_equiv
_atom_site.pdbx_PDB_model_num
1 ATOM N N . GLY 57.58 1
2 ATOM C "C1'" A GLY 3.05 1
3 ATOM H H . GLY 57.58 1
4 HETATM O O5' . HOH 655.35
1
5 HETATM D D . HOH 1.00 1
6 HETATM C 'C A' B LIG 100.00 1
#
loop_
_atom_site_anisotrop.id
_atom_site_anisotrop.B_iso_or_equiv
1 999.99
"""


SYN_TLS = """data_9tls
#
_refine.details
;
loop_
_atom_site_anisotrop.id
_atom_site_anisotrop.U[1][1]
;
loop_
_atom_site.id
_atom_site.group_PDB
_atom_site.type_symbol
_atom_site.label_comp_id
_atom_site.B_iso_or_equiv
_atom_site.pdbx_PDB_model_num
1 ATOM N GLY 31.58 1
2 ATOM C GLY 3.05 1
3 HETATM O HOH 20.00 1
4 HETATM O HOH 20.00 1
#
loop_
_atom_site_anisotrop.id
_atom_site_anisotrop.type_symbol
_atom_site_anisotrop.U[1][1]
_atom_site_anisotrop.U[2][2]
_atom_site_anisotrop.U[3][3]
_atom_site_anisotrop.U[1][2]
1 N 0.499965 0.299965 0.399965 0.1
2 C 0.0386287 0.0386287 0.0386287 0
3 O 0.253303 0.253303 0.253303 0
#
"""


def _tls_case(text):
    lines = text.splitlines()
    kept = []
    vals, _ = parse_atom_site(lines, "9tls", kept)
    return tls_total_b_check(vals, kept, parse_anisotrop(lines))


def cmd_selftest():
    # TLS total-B rule: full polymer coverage + Beq match passes (water 4
    # has no anisotrop row, which is allowed for HETATM).
    ok, info = _tls_case(SYN_TLS)
    assert ok and info["anisotrop_rows"] == 3 and info["polymer_atoms"] == 2, info
    # missing polymer anisotrop row -> fails (a)
    ok, info = _tls_case(SYN_TLS.replace("2 C 0.0386287 0.0386287 0.0386287 0\n", ""))
    assert not ok and info["polymer_atoms_without_anisotrop"] == 1, info
    # residual-only B (Beq of the anisotrop U != B_iso_or_equiv) -> fails (b)
    ok, info = _tls_case(SYN_TLS.replace("2 ATOM C GLY 3.05 1", "2 ATOM C GLY 3.08 1"))
    assert not ok and info["beq_mismatch_atoms"] == 1, info
    # mismatch on a HETATM that does have an anisotrop row also fails (b)
    ok, info = _tls_case(SYN_TLS.replace("3 HETATM O HOH 20.00 1", "3 HETATM O HOH 2.00 1"))
    assert not ok and info["beq_mismatch_atoms"] == 1, info
    # no anisotrop loop at all (only the fake one inside the text field) -> fails (a)
    no_loop = SYN_TLS.split("#\nloop_\n_atom_site_anisotrop.id\n_atom_site_anisotrop.type")[0]
    ok, info = _tls_case(no_loop)
    assert not ok and info["anisotrop_rows"] == 0 and info["polymer_atoms_without_anisotrop"] == 2, info
    vals, st = parse_atom_site(SYN.splitlines(), "9xyz")
    assert list(vals) == [5758, 305, 65535, 10000], list(vals)
    assert st["hydrogen_rows_dropped"] == 2 and st["kept_alt_conformer_atoms"] == 2, st
    assert st["kept_water_atoms"] == 1 and st["atom_site_rows"] == 6, st
    assert tokenize("a 'b c' \"d'e\" O5' x") == ["a", "b c", "d'e", "O5'", "x"]
    for bad, exc in (("57.5 1", Policy), ("57.580 1", Policy), ("0.00 1", Policy),
                     ("? 1", Policy), ("57.58 2", Policy), ("57.58", Malformed)):
        t = SYN.replace("1 ATOM N N . GLY 57.58 1", "1 ATOM N N . GLY " + bad)
        try:
            parse_atom_site(t.splitlines(), "9xyz")
        except exc:
            pass
        else:
            raise AssertionError("expected %s for %r" % (exc.__name__, bad))
    try:
        parse_atom_site(SYN.splitlines(), "1abc")
    except Malformed:
        pass
    else:
        raise AssertionError("entry name check")
    try:
        parse_atom_site(["<html>404</html>"], "9xyz")
    except Malformed:
        pass
    else:
        raise AssertionError("html check")
    print("selftest ok")
    return 0


def main(argv):
    if len(argv) >= 2 and argv[1] == "check-json":
        return cmd_check_json(argv[2], argv[3])
    if len(argv) >= 2 and argv[1] == "validate-cif":
        return cmd_validate_cif(argv[2], argv[3])
    if len(argv) >= 2 and argv[1] == "selftest":
        return cmd_selftest()
    if len(argv) >= 2 and argv[1] == "build":
        import argparse
        ap = argparse.ArgumentParser()
        ap.add_argument("--repo-root", required=True)
        ap.add_argument("--data-dir", required=True)
        ap.add_argument("--population", required=True)
        a = ap.parse_args(argv[2:])
        return cmd_build(a.repo_root, a.data_dir, a.population)
    print(__doc__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
