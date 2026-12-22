#!/usr/bin/env python3
"""Independent verifier for pdbredo_xray_final_model_atom_bfactor_centi_u16.

Re-derives every sample from the stored gzip cif with a separate parser
(regex tokenizer, one row per line, decimal arithmetic via str.partition),
and checks the bytes, the index, the floors, degeneracy and manifest counts.
Same value policy as build: model 1 only, drop type_symbol H/D, keep every
other atom_site row in file order, B text on the 2-decimal lattice in
(0, 655.35].
"""
import argparse
import gzip
import hashlib
import json
import math
import os
import re
import sys
from collections import Counter

DATASET_ID = "pdbredo_xray_final_model_atom_bfactor_centi_u16"
SERIES_ID = "atom_b_iso_or_equiv_centi_u16"
POP_SHA256 = "e17739007e5351f8c443b6d87c0dba1771fcb77161d8b5a283a3aaf4471b20d3"
TOK = re.compile(r"'(?:[^']|'(?=\S))*'(?=\s|$)|\"(?:[^\"]|\"(?=\S))*\"(?=\s|$)|\S+")
FAIL = []


def fail(msg):
    FAIL.append(msg)
    print("FAIL " + msg)


def unq(t):
    if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"":
        return t[1:-1]
    return t


def find_loop(lines, prefix):
    """Index of the first key line of the loop whose keys start with prefix
    ('loop_' immediately followed by such a key), skipping ;-text fields and
    stopping at a second data block. None if absent."""
    k, n = 1, len(lines)
    in_text = False
    while k < n:
        ln = lines[k]
        if in_text:
            in_text = not ln.startswith(";")
        elif ln.startswith(";"):
            in_text = True
        elif ln.lower().startswith("data_"):
            return None
        elif ln.strip() == "loop_" and k + 1 < n and lines[k + 1].strip().startswith(prefix):
            return k + 1
        k += 1
    return None


def loop_names(lines, k, prefix):
    names = []
    while lines[k].strip().startswith(prefix):
        names.append(lines[k].split()[0])
        k += 1
    return names, k


def rederive(text, pdb_id, rows_out=None):
    lines = text.split("\n")
    if lines[0].strip().lower() != "data_" + pdb_id:
        raise ValueError("data block name")
    start = find_loop(lines, "_atom_site.")
    if start is None:
        raise ValueError("no atom_site loop")
    names, k = loop_names(lines, start, "_atom_site.")
    n = len(lines)
    pos = {nm: i for i, nm in enumerate(names)}
    ib, it, im = pos["_atom_site.B_iso_or_equiv"], pos["_atom_site.type_symbol"], pos["_atom_site.pdbx_PDB_model_num"]
    iid, ig = pos["_atom_site.id"], pos["_atom_site.group_PDB"]
    out = []
    while k < n:
        s = lines[k].strip()
        k += 1
        if not s:
            continue
        if s[0] in "#_;" or s == "loop_":
            break
        toks = [unq(t) for t in TOK.findall(s)]
        if len(toks) != len(names):
            raise ValueError("row has %d tokens, expected %d" % (len(toks), len(names)))
        if toks[im] != "1":
            raise ValueError("model %s" % toks[im])
        if toks[it] in ("H", "D", "h", "d"):
            continue
        whole, dot, frac = toks[ib].partition(".")
        if not (dot and whole.isdigit() and frac.isdigit() and len(frac) == 2 and 1 <= len(whole) <= 3):
            raise ValueError("B text %r" % toks[ib])
        v = int(whole) * 100 + int(frac)
        if not 0 < v <= 65535:
            raise ValueError("B %r" % toks[ib])
        out.append(v)
        if rows_out is not None:
            rows_out.append((toks[iid], toks[ig]))
    return out


def tls_total(text, vals, rows):
    """Independent TLS total-B rule. Returns (passes, n_aniso_rows, n_polymer).

    (a) every kept group_PDB == ATOM row has an _atom_site_anisotrop row with
        the same id; (b) every anisotrop row matched to a kept atom has
        |8 pi^2/3 (U11+U22+U33) - B| <= 0.02 A^2 (float arithmetic on the
        printed U tokens).
    """
    lines = text.split("\n")
    start = find_loop(lines, "_atom_site_anisotrop.")
    aniso = {}
    if start is not None:
        names, k = loop_names(lines, start, "_atom_site_anisotrop.")
        pos = {nm: i for i, nm in enumerate(names)}
        cols = [pos["_atom_site_anisotrop.id"], pos["_atom_site_anisotrop.U[1][1]"],
                pos["_atom_site_anisotrop.U[2][2]"], pos["_atom_site_anisotrop.U[3][3]"]]
        while k < len(lines):
            s = lines[k].strip()
            k += 1
            if not s:
                continue
            if s[0] in "#_;" or s == "loop_":
                break
            toks = [unq(t) for t in TOK.findall(s)]
            if len(toks) != len(names):
                raise ValueError("anisotrop row has %d tokens, expected %d" % (len(toks), len(names)))
            aniso[toks[cols[0]]] = sum(float(toks[c]) for c in cols[1:])
    factor = 8 * math.pi * math.pi / 3
    polymer = 0
    good = True
    for v, (aid, grp) in zip(vals, rows):
        tr = aniso.get(aid)
        if grp == "ATOM":
            polymer += 1
            if tr is None:
                good = False
        if tr is not None and abs(factor * tr - v / 100) > 0.02:
            good = False
    return good and polymer > 0, len(aniso), polymer


SELF_TLS = """data_9tls
loop_
_atom_site.id
_atom_site.group_PDB
_atom_site.type_symbol
_atom_site.B_iso_or_equiv
_atom_site.pdbx_PDB_model_num
1 ATOM N 31.58 1
2 ATOM C 3.05 1
3 HETATM O 20.00 1
#
loop_
_atom_site_anisotrop.id
_atom_site_anisotrop.U[1][1]
_atom_site_anisotrop.U[2][2]
_atom_site_anisotrop.U[3][3]
1 0.499965 0.299965 0.399965
2 0.0386287 0.0386287 0.0386287
#
"""


def selftest():
    def case(t):
        rows = []
        vals = rederive(t, "9tls", rows)
        return tls_total(t, vals, rows)
    assert case(SELF_TLS) == (True, 2, 2)
    assert case(SELF_TLS.replace("2 0.0386287 0.0386287 0.0386287\n", ""))[0] is False
    assert case(SELF_TLS.replace("2 ATOM C 3.05 1", "2 ATOM C 3.08 1"))[0] is False
    assert case(SELF_TLS.split("#\nloop_\n_atom_site_anisotrop")[0]) == (False, 0, 2)


def manifest_counts(path):
    text = open(path).read()
    blocks = text.split("[[series]]")[1:]
    res = {}
    for b in blocks:
        sid = re.search(r'^id = "([^"]+)"', b, re.M).group(1)
        sc = int(re.search(r"^sample_count = (\d+)", b, re.M).group(1))
        tb = int(re.search(r"^total_size_bytes = (\d+)", b, re.M).group(1))
        res[sid] = (sc, tb)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", required=True)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--population", required=True)
    ap.add_argument("--manifest", required=True)
    a = ap.parse_args()
    selftest()
    base = os.path.join(a.repo_root, a.data_dir)
    dl = os.path.join(base, "downloads", DATASET_ID)

    pop_raw = open(a.population, "rb").read()
    if hashlib.sha256(pop_raw).hexdigest() != POP_SHA256:
        fail("population sha256")
    pop = pop_raw.decode().split()

    sel_lines = open(os.path.join(dl, "selection.tsv")).read().splitlines()
    m = re.match(r"^# stride=(25|50) population_sha256=" + POP_SHA256 + "$", sel_lines[0])
    if not m:
        fail("selection header")
        return 1
    stride = int(m.group(1))
    cols = sel_lines[1].split("\t")
    sel = [dict(zip(cols, l.split("\t"))) for l in sel_lines[2:] if l]
    if [r["pdb_id"] for r in sel] != pop[0::stride]:
        fail("selection is not population[0::%d]" % stride)
    status = Counter(r["status"] for r in sel)
    ok_ids = [r["pdb_id"] for r in sel if r["status"] == "ok"]
    print("selection stride=%d entries=%d status=%s" % (stride, len(sel), dict(status)))
    if status.get("invalid", 0) > len(sel) // 100:
        fail("too many invalid entries")

    idx_path = os.path.join(base, "index", DATASET_ID, "samples.jsonl")
    rows = [json.loads(l) for l in open(idx_path) if l.strip()]
    by_id = {r["pdb_id"]: r for r in rows}
    if len(by_id) != len(rows):
        fail("duplicate pdb_id in index")
    req = ("dataset_id", "series_id", "sample_path", "numeric_kind", "bit_width", "endianness",
           "element_size_bytes", "sample_size_bytes", "value_count")
    selmap = {r["pdb_id"]: r for r in sel}
    hashes = Counter()
    pooled = Counter()
    total_vals = 0
    seen = set()
    degenerate_excluded = []
    tls_excluded = []
    ok_tls = 0
    for pid in ok_ids:
        r = by_id.get(pid)
        is_tls = selmap[pid]["dotls"] == "True"
        ok_tls += is_tls
        if r is None:
            # Only acceptable if the entry is degenerate (constant B), which the
            # build excludes; re-derive independently to confirm.
            gz = os.path.join(dl, "cif", pid + "_final.cif.gz")
            try:
                raw = gzip.decompress(open(gz, "rb").read())
                if hashlib.sha256(raw).hexdigest() != selmap[pid]["cif_sha256"]:
                    raise ValueError("upstream cif sha256")
                text = raw.decode("ascii")
                rrows = []
                rv = rederive(text, pid, rrows)
                tls_pass = tls_total(text, rv, rrows)[0] if is_tls else True
            except Exception as e:  # noqa: BLE001
                fail("%s: ok in selection, missing from index, re-derivation failed: %s" % (pid, e))
                continue
            if not tls_pass:
                tls_excluded.append(pid)
                continue
            topc = Counter(rv).most_common(1)[0][1] if rv else 0
            if len(set(rv)) >= 2 and 2 * topc < len(rv):
                fail("%s: ok in selection but missing from index (not degenerate, TLS rule passes)" % pid)
            else:
                degenerate_excluded.append(pid)
            continue
        seen.add(pid)
        for f in req:
            if f not in r:
                fail("%s: index lacks %s" % (pid, f))
        if (r["dataset_id"], r["series_id"], r["numeric_kind"], r["bit_width"], r["endianness"],
                r["element_size_bytes"]) != (DATASET_ID, SERIES_ID, "uint", 16, "little", 2):
            fail("%s: index type fields" % pid)
        if r["sample_path"] != "samples/%s/%s/%s.u16" % (DATASET_ID, SERIES_ID, pid):
            fail("%s: sample_path" % pid)
        gz = os.path.join(dl, "cif", pid + "_final.cif.gz")
        raw = gzip.decompress(open(gz, "rb").read())
        if hashlib.sha256(raw).hexdigest() != selmap[pid]["cif_sha256"]:
            fail("%s: upstream cif sha256" % pid)
            continue
        try:
            text = raw.decode("ascii")
            rrows = []
            vals = rederive(text, pid, rrows)
            tls_pass, n_an, n_poly = tls_total(text, vals, rrows)
        except Exception as e:  # noqa: BLE001
            fail("%s: re-derivation failed: %s" % (pid, e))
            continue
        if is_tls and not tls_pass:
            fail("%s: TLS entry in index but B_iso_or_equiv is not the total B (coverage/Beq rule)" % pid)
        if (r.get("anisotrop_rows"), r.get("polymer_atoms")) != (n_an, n_poly):
            fail("%s: index anisotrop_rows/polymer_atoms" % pid)
        if r.get("pdbredo_tls") != selmap[pid]["dotls"]:
            fail("%s: index pdbredo_tls" % pid)
        data = b"".join(v.to_bytes(2, "little") for v in vals)
        disk = open(os.path.join(base, r["sample_path"]), "rb").read()
        if disk != data:
            fail("%s: sample bytes differ from independent re-derivation" % pid)
            continue
        if r["sample_size_bytes"] != len(disk) or r["value_count"] != len(vals):
            fail("%s: index size/count" % pid)
        if r["min"] != min(vals) or r["max"] != max(vals) or r["sha256"] != hashlib.sha256(disk).hexdigest():
            fail("%s: index min/max/sha256" % pid)
        if len(set(vals)) < 2:
            fail("%s: constant sample" % pid)
        if 2 * Counter(vals).most_common(1)[0][1] >= len(vals):
            fail("%s: degenerate sample (one value >= 50%%)" % pid)
        hashes[r["sha256"]] += 1
        pooled.update(vals)
        total_vals += len(vals)
    print("degenerate (constant or >=50%% single-value B) ok entries excluded by build, re-derived: %s" % degenerate_excluded)
    print("TLS ok entries whose B_iso_or_equiv is not total B (excluded by build, re-derived): %d of %d"
          % (len(tls_excluded), ok_tls))
    if len(degenerate_excluded) > max(1, len(ok_ids) // 100):
        fail("too many degenerate entries: %d" % len(degenerate_excluded))
    if len(tls_excluded) > ok_tls // 4:
        fail("too many tls_b_not_total entries: %d of %d ok TLS entries" % (len(tls_excluded), ok_tls))
    extra = set(by_id) - seen
    if extra:
        fail("index rows not backed by ok selection entries: %d" % len(extra))
    out_dir = os.path.join(base, "samples", DATASET_ID, SERIES_ID)
    on_disk = sorted(f for f in os.listdir(out_dir))
    if on_disk != sorted(pid + ".u16" for pid in by_id):
        fail("sample directory contents differ from index")

    n = len(rows)
    vc = sorted(r["value_count"] for r in rows)
    median = vc[n // 2] if n else 0
    dup = sum(c - 1 for c in hashes.values() if c > 1)
    top_share = pooled.most_common(1)[0][1] / total_vals if total_vals else 1.0
    print("samples=%d values=%d bytes=%d median=%d min_count=%d distinct_pooled=%d top_share=%.5f dup=%d"
          % (n, total_vals, 2 * total_vals, median, vc[0] if vc else 0, len(pooled), top_share, dup))
    if not (total_vals >= 10000 or 2 * total_vals >= 100000):
        fail("aggregate floor")
    if median < 1000:
        fail("median floor")
    if top_share >= 0.8:
        fail("pooled single-value share >= 0.8")
    if dup > max(1, n // 20):
        fail("too many byte-identical samples: %d" % dup)
    if 2 * total_vals > 1_000_000_000:
        fail("primary bytes over 1 GB")
    mc = manifest_counts(a.manifest)
    if mc.get(SERIES_ID) != (n, 2 * total_vals):
        fail("manifest sample_count/total_size_bytes %s != realized (%d, %d)" % (mc.get(SERIES_ID), n, 2 * total_vals))
    if FAIL:
        print("verify FAILED: %d problems" % len(FAIL))
        return 1
    print("verify ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
