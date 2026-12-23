"""Build NOE distance upper-limit float64 samples from wwPDB NEF files.

One sample per PDB entry: the _nef_distance_restraint.upper_limit of the first
contribution row of every restraint_id, from the entry's
_nef_distance_restraint_list saveframes whose restraint_origin is 'noe' and
which sit on the calibrated 0.01-Angstrom decimal lattice. Pure stdlib.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import struct
import sys
from collections import Counter

DATASET_ID = "wwpdb_nmr_nef_cyana_noe_distance_upper_limit_f64"
SERIES_ID = DATASET_ID
NATURAL_RECORD_KIND = "pdb_nmr_entry_noe_distance_restraint_upper_limits"

# Regime filter (see manifest / README).
LIST_TOKEN_RE = re.compile(r"^[0-9]+(\.[0-9]{1,2})?$")
TWO_DEC_RE = re.compile(r"^[0-9]+\.[0-9]{2}$")
MAX_F32_EXACT_SHARE = 0.25
MIN_RESTRAINTS = 500
MIN_DISTINCT = 50
MAX_TOP_SHARE = 0.80
MIN_VALUE = 1.5
MAX_VALUE = 15.0
# A lattice list whose atom-pair keys are >= 50% already covered by earlier
# kept lists of the same entry is a re-deposited version and is skipped whole.
MIN_REDUNDANT_OVERLAP = 0.50

T = "_nef_distance_restraint."
KEY_TAGS = ["chain_code_1", "sequence_code_1", "atom_name_1",
            "chain_code_2", "sequence_code_2", "atom_name_2"]


# ---------------------------------------------------------------- STAR parse
def tokenize_line(line):
    """STAR tokens of one line: bare, 'single' or "double" quoted.

    A quote closes only when followed by whitespace or end of line, so bare
    tokens such as H5' and quoted values such as 'metal coordination' work.
    Returns a list of (token, quoted)."""
    toks = []
    i, n = 0, len(line)
    while i < n:
        c = line[i]
        if c in " \t":
            i += 1
            continue
        if c == "#":
            break
        if c in "'\"":
            j = i + 1
            while True:
                k = line.find(c, j)
                if k < 0:
                    raise ValueError("unterminated quote: %r" % line)
                if k + 1 >= n or line[k + 1] in " \t":
                    toks.append((line[i + 1:k], True))
                    i = k + 1
                    break
                j = k + 1
            continue
        j = i
        while j < n and line[j] not in " \t":
            j += 1
        toks.append((line[i:j], False))
        i = j
    return toks


def iter_tokens(lines):
    in_semi = False
    buf = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if in_semi:
            if line.startswith(";"):
                in_semi = False
                yield ("\n".join(buf), True)
                buf = []
                for t in tokenize_line(line[1:]):
                    yield t
            else:
                buf.append(line)
            continue
        if line.startswith(";"):
            in_semi = True
            buf = [line[1:]]
            continue
        for t in tokenize_line(line):
            yield t
    if in_semi:
        raise ValueError("unterminated semicolon text field")


def parse_saveframes(lines):
    """Return saveframes as dicts {name, items{tag: value}, loops[(tags, rows)]}."""
    frames = []
    cur = None
    pending = None
    loop_tags = None
    loop_vals = None
    in_tags = False

    def close_loop():
        nonlocal loop_tags, loop_vals, in_tags
        if loop_tags is not None:
            nt = len(loop_tags)
            if nt == 0 or len(loop_vals) % nt:
                raise ValueError("loop value count %d not a multiple of %d tags (%s)"
                                 % (len(loop_vals), nt, loop_tags[:1]))
            if cur is not None:
                cur["loops"].append((loop_tags,
                                     [loop_vals[i:i + nt] for i in range(0, len(loop_vals), nt)]))
        loop_tags = None
        loop_vals = None
        in_tags = False

    for tok, quoted in iter_tokens(lines):
        low = tok.lower()
        if loop_tags is not None:
            if not quoted and in_tags and tok.startswith("_"):
                loop_tags.append(tok)
                continue
            if not quoted and low == "stop_":
                close_loop()
                continue
            if not quoted and (tok.startswith("_") or low == "loop_"
                               or low.startswith("save_") or low.startswith("data_")):
                close_loop()
            else:
                in_tags = False
                loop_vals.append(tok)
                continue
        if pending is not None:
            if cur is not None:
                cur["items"][pending] = tok
            pending = None
            continue
        if quoted:
            raise ValueError("unexpected quoted value %r" % tok)
        if low == "loop_":
            loop_tags, loop_vals, in_tags = [], [], True
            continue
        if low.startswith("save_"):
            if cur is not None:
                frames.append(cur)
            cur = None if tok == "save_" else {"name": tok[5:], "items": {}, "loops": []}
            continue
        if low.startswith("data_"):
            continue
        if tok.startswith("_"):
            pending = tok
            continue
        raise ValueError("stray token %r" % tok)
    if loop_tags is not None:
        close_loop()
    if pending is not None:
        raise ValueError("tag without value %r" % pending)
    if cur is not None:
        frames.append(cur)
    return frames


def distance_lists(lines):
    out = []
    for sf in parse_saveframes(lines):
        it = sf["items"]
        if it.get("_nef_distance_restraint_list.sf_category") != "nef_distance_restraint_list":
            continue
        loops = [(tags, rows) for tags, rows in sf["loops"] if tags and tags[0].startswith(T)]
        out.append({
            "framecode": it.get("_nef_distance_restraint_list.sf_framecode", sf["name"]),
            "origin": it.get("_nef_distance_restraint_list.restraint_origin"),
            "potential_type": it.get("_nef_distance_restraint_list.potential_type"),
            "loops": loops,
        })
    return out


# ---------------------------------------------------------------- extraction
def f32_exact(v):
    return struct.unpack("<f", struct.pack("<f", v))[0] == v


def list_tokens(lst):
    """First contribution row per restraint_id, in stored order.

    Returns list of (pair_key, token); '.'/'?' upper limits are skipped."""
    out = []
    for tags, rows in lst["loops"]:
        col = {t: i for i, t in enumerate(tags)}
        if T + "restraint_id" not in col or T + "upper_limit" not in col:
            raise ValueError("distance loop without restraint_id/upper_limit in %s" % lst["framecode"])
        ri, ui = col[T + "restraint_id"], col[T + "upper_limit"]
        kidx = [col.get(T + k) for k in KEY_TAGS]
        seen = set()
        for r in rows:
            rid = r[ri]
            if rid in seen:
                continue
            seen.add(rid)
            tok = r[ui]
            if tok in (".", "?"):
                continue
            a = tuple(r[i] if i is not None else "" for i in kidx[:3])
            b = tuple(r[i] if i is not None else "" for i in kidx[3:])
            out.append(((min(a, b), max(a, b)), tok))
    return out


def classify_list(tokens):
    """Return None when the list sits on the 0.01-A calibrated lattice, else a reason."""
    if not tokens:
        return "no_upper_limits"
    for _, t in tokens:
        if not LIST_TOKEN_RE.match(t):
            return "token_off_lattice(%s)" % t
    if not any(TWO_DEC_RE.match(t) for _, t in tokens):
        return "no_two_decimal_tokens(class_bins)"
    vals = [float(t) for _, t in tokens]
    share = sum(1 for v in vals if f32_exact(v)) / len(vals)
    if share >= MAX_F32_EXACT_SHARE:
        return "float32_exact_share_%.3f(class_bins)" % share
    return None


def extract_entry(lines):
    """Apply the full selection to one parsed NEF file.

    Returns (values_or_None, info)."""
    lists = distance_lists(lines)
    info = {"lists": [], "kept_lists": [], "cross_list_duplicates": 0,
            "redundant_lists_skipped": 0, "redundant_values_skipped": 0}
    seen_keys = set()
    pair_union = set()   # atom-pair keys (bound excluded) of earlier kept lists
    values = []
    tokens_kept = []
    for lst in lists:
        origin = (lst["origin"] or "").strip().lower()
        rec = {"framecode": lst["framecode"], "origin": lst["origin"]}
        if origin != "noe":
            rec["status"] = "skip_origin"
            info["lists"].append(rec)
            continue
        toks = list_tokens(lst)
        rec["restraints"] = len(toks)
        reason = classify_list(toks)
        if reason:
            rec["status"] = "skip_" + reason
            info["lists"].append(rec)
            continue
        pairs = {key for key, _ in toks}
        if info["kept_lists"]:
            overlap = len(pairs & pair_union) / len(pairs)
            rec["pair_overlap"] = round(overlap, 4)
            if overlap >= MIN_REDUNDANT_OVERLAP:
                rec["status"] = "skip_redundant_version"
                info["lists"].append(rec)
                info["redundant_lists_skipped"] += 1
                info["redundant_values_skipped"] += len(toks)
                continue
        pair_union |= pairs
        rec["status"] = "kept"
        info["lists"].append(rec)
        info["kept_lists"].append(lst["framecode"])
        list_keys = []
        for key, tok in toks:
            full = (key, tok)
            if full in seen_keys:
                info["cross_list_duplicates"] += 1
                continue
            list_keys.append(full)
            tokens_kept.append(tok)
        seen_keys.update(list_keys)
    if not info["kept_lists"]:
        noe = [r for r in info["lists"] if r["status"] != "skip_origin"]
        if not lists:
            return None, dict(info, reason="no_distance_lists")
        if not noe:
            return None, dict(info, reason="no_noe_lists")
        return None, dict(info, reason="no_lattice_noe_list:" + ";".join(r["status"] for r in noe))
    values = [float(t) for t in tokens_kept]
    n = len(values)
    c = Counter(values)
    top_val, top_n = c.most_common(1)[0]
    f32s = sum(1 for v in values if f32_exact(v)) / n
    info.update(restraints=n, distinct=len(c), float32_exact_share=round(f32s, 4),
                top_value=top_val, top_share=round(top_n / n, 4),
                min=min(values), max=max(values))
    if n < MIN_RESTRAINTS:
        return None, dict(info, reason="restraints_%d_lt_%d" % (n, MIN_RESTRAINTS))
    if len(c) < MIN_DISTINCT:
        return None, dict(info, reason="distinct_%d_lt_%d" % (len(c), MIN_DISTINCT))
    if f32s >= MAX_F32_EXACT_SHARE:
        return None, dict(info, reason="entry_float32_exact_share_%.3f" % f32s)
    if top_n / n >= MAX_TOP_SHARE:
        return None, dict(info, reason="fill_top_value_%s_share_%.3f" % (top_val, top_n / n))
    if min(values) < MIN_VALUE or max(values) > MAX_VALUE:
        return None, dict(info, reason="range_%.2f_%.2f_outside_%.1f_%.1f"
                          % (min(values), max(values), MIN_VALUE, MAX_VALUE))
    return values, info


# ---------------------------------------------------------------- driver
def read_status(path):
    ok = {}
    for line in open(path):
        p = line.rstrip("\n").split("\t")
        if len(p) >= 4 and p[1] == "ok":
            ok[p[0]] = p[3]
    return ok


def read_pins(path):
    rows = []
    with open(path) as fh:
        header = fh.readline().rstrip("\n").split("\t")
        for line in fh:
            rows.append(dict(zip(header, line.rstrip("\n").split("\t"))))
    return rows


def build(a):
    pins = sorted(read_pins(a.file_list), key=lambda p: p["pdb_id"])
    ok = read_status(a.status)
    payload_owner = {}   # sample sha256 -> pdb_id of the earlier kept entry
    red = Counter()      # redundant-version and exact-duplicate bookkeeping
    series_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(series_dir, exist_ok=True)
    for f in os.listdir(series_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(series_dir, f))
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    index_rows = []
    excluded = []
    reasons = Counter()
    n_missing = 0
    for pin in pins:
        pid = pin["pdb_id"]
        if pid not in ok:
            n_missing += 1
            excluded.append({"pdb_id": pid, "reason": "not_downloaded"})
            reasons["not_downloaded"] += 1
            continue
        path = os.path.join(a.nef_dir, pid + "_nmr-data.nef.gz")
        src_sha = hashlib.sha256(open(path, "rb").read()).hexdigest()
        if src_sha != ok[pid]:
            raise SystemExit("sha256 of %s differs from download_status.tsv" % path)
        with gzip.open(path, "rt", encoding="utf-8", errors="strict") as fh:
            values, info = extract_entry(fh)
        if info["redundant_lists_skipped"]:
            red["redundant_lists_skipped"] += info["redundant_lists_skipped"]
            red["redundant_values_skipped"] += info["redundant_values_skipped"]
            red["entries_with_redundant_lists"] += 1
        if values is None:
            r = info["reason"]
            excluded.append(dict(pdb_id=pid, **{k: v for k, v in info.items() if k != "lists"},
                                 lists=info["lists"]))
            reasons[re.sub(r"_[0-9.]+.*$", "", r.split(":")[0])] += 1
            continue
        payload = struct.pack("<%dd" % len(values), *values)
        sample_sha = hashlib.sha256(payload).hexdigest()
        if sample_sha in payload_owner:
            r = "duplicate_sample_of:" + payload_owner[sample_sha]
            excluded.append(dict(pdb_id=pid, reason=r, restraints=len(values),
                                 kept_lists=info["kept_lists"], lists=info["lists"]))
            reasons["duplicate_sample"] += 1
            print("excluded %s %s" % (pid, r))
            continue
        payload_owner[sample_sha] = pid
        if info["cross_list_duplicates"]:
            red["cross_list_duplicates_dropped"] += info["cross_list_duplicates"]
            red["entries_with_cross_list_duplicates"] += 1
        if info["redundant_lists_skipped"]:
            red["kept_entries_with_redundant_lists"] += 1
        rel =os.path.join("samples", DATASET_ID, SERIES_ID, pid + ".bin")
        with open(os.path.join(a.data_root, rel), "wb") as fh:
            fh.write(payload)
        stored = struct.unpack("<%dd" % len(values), payload)
        index_rows.append({
            "dataset_id": DATASET_ID,
            "series_id": SERIES_ID,
            "sample_path": rel,
            "numeric_kind": "float",
            "bit_width": 64,
            "float_format": "ieee754",
            "endianness": "little",
            "element_size_bytes": 8,
            "sample_size_bytes": len(payload),
            "value_count": len(values),
            "role": "primary",
            "natural_record_kind": NATURAL_RECORD_KIND,
            "pdb_id": pid,
            "source_url": pin["url"],
            "source_sha256": src_sha,
            "noe_lists": info["kept_lists"],
            "cross_list_duplicates_dropped": info["cross_list_duplicates"],
            "distinct_values": info["distinct"],
            "float32_exact_share": info["float32_exact_share"],
            "top_value": info["top_value"],
            "top_share": info["top_share"],
            "min": min(stored),
            "max": max(stored),
            "sample_sha256": sample_sha,
            "redundant_lists_skipped": info["redundant_lists_skipped"],
        })
        print("kept %s restraints=%d distinct=%d f32=%.3f top=%s@%.3f lists=%s"
              % (pid, len(values), info["distinct"], info["float32_exact_share"],
                 info["top_value"], info["top_share"], ",".join(info["kept_lists"])))
    with open(a.index, "w") as fh:
        for r in index_rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    with open(a.excluded, "w") as fh:
        for r in excluded:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    counts = sorted(r["value_count"] for r in index_rows)
    stats = {
        "dataset_id": DATASET_ID,
        "pinned_files": len(pins),
        "downloaded_files": len(ok),
        "not_downloaded": n_missing,
        "samples": len(index_rows),
        "values": sum(counts),
        "bytes": sum(r["sample_size_bytes"] for r in index_rows),
        "median_values": counts[len(counts) // 2] if counts else 0,
        "min_values": counts[0] if counts else 0,
        "max_values": counts[-1] if counts else 0,
        "excluded_entries": len(excluded),
        "exclusion_reasons": dict(reasons.most_common()),
        "duplicate_samples_excluded": reasons["duplicate_sample"],
        "skip_redundant_version_lists": red["redundant_lists_skipped"],
        "skip_redundant_version_values": red["redundant_values_skipped"],
        "skip_redundant_version_entries": red["entries_with_redundant_lists"],
        "skip_redundant_version_kept_entries": red["kept_entries_with_redundant_lists"],
        "cross_list_exact_duplicates_dropped": red["cross_list_duplicates_dropped"],
        "cross_list_exact_duplicate_entries": red["entries_with_cross_list_duplicates"],
        "framecode_program_prefixes": dict(Counter(
            re.sub(r"^nef_distance_restraint_list_", "", fc).split("_distance")[0].split("/")[0]
            for r in index_rows for fc in r["noe_lists"]).most_common()),
    }
    with open(a.stats, "w") as fh:
        json.dump(stats, fh, indent=2, sort_keys=True)
    print(json.dumps(stats, indent=2, sort_keys=True))
    if not index_rows:
        raise SystemExit("no samples produced")


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--file-list", required=True)
    p.add_argument("--status", required=True)
    p.add_argument("--nef-dir", required=True)
    p.add_argument("--samples-dir", required=True)
    p.add_argument("--index", required=True)
    p.add_argument("--stats", required=True)
    p.add_argument("--excluded", required=True)
    p.add_argument("--data-root", required=True)
    build(p.parse_args())


if __name__ == "__main__":
    main()
