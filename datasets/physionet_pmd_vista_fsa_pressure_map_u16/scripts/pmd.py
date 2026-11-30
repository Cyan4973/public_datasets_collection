#!/usr/bin/env python3
"""PhysioNet PmatData (pmd 1.0.0) Experiment I pressure-mat frames -> uint16.

Subcommands:
  resources        print "relpath size sha256" for the 221 pinned files
  check-downloads  size/sha256 + structural check of every downloaded file
  selftest         run both decoders on synthetic inputs (positive/negative)
  build            emit one <u2 sample per posture file + samples.jsonl + stats
  verify           independently re-derive every sample and check the index

Pure standard library. Two independent decoders:
  * build  : bytes.split / int() / array('H') (byteswapped on big-endian hosts)
  * verify : regex tokenizer / struct.pack('<2048H') per frame, byte compare
Both apply the same policy: each line (CRLF or LF, trailing tabs/spaces
stripped) must hold exactly 2048 tab-separated unsigned decimal integers
(<= 65535); a single trailing empty line is allowed, any other empty line,
sign, decimal point, non-digit token or out-of-range value is fatal.
"""
import argparse
import array
import hashlib
import json
import os
import re
import struct
import sys
import tomllib

DATASET_ID = "physionet_pmd_vista_fsa_pressure_map_u16"
SERIES_ID = "fsa_softflex2048_pressure_frames_u16"
ROWS, COLS = 64, 32
NSENS = ROWS * COLS  # 2048
MIN_FRAMES, MAX_FRAMES = 20, 400
EXPECTED_FILES = 221
HERE = os.path.dirname(os.path.abspath(__file__))
FILES_TSV = os.path.join(HERE, "pmd_files.tsv")
# A "scrambled" frame: many readings are exact non-zero multiples of 256
# (observed once per file, at frame index 1, during probing). Reported only.
SCRAMBLE_MIN_COUNT = 100


def die(msg):
    print("FATAL: " + msg, file=sys.stderr)
    sys.exit(1)


def load_resources():
    rows = []
    with open(FILES_TSV) as f:
        for line in f:
            if line.startswith("#") or not line.strip():
                continue
            rel, size, sha = line.rstrip("\n").split("\t")
            m = re.fullmatch(r"experiment-i/S(\d+)/(\d+)\.txt", rel)
            if not m or not re.fullmatch(r"[0-9a-f]{64}", sha):
                die("bad pinned row %r" % line)
            rows.append((rel, int(size), sha, int(m.group(1)), int(m.group(2))))
    if len(rows) != EXPECTED_FILES:
        die("expected %d pinned files, got %d" % (EXPECTED_FILES, len(rows)))
    pairs = sorted((s, p) for _, _, _, s, p in rows)
    if pairs != [(s, p) for s in range(1, 14) for p in range(1, 18)]:
        die("pinned set is not S1..S13 x postures 1..17")
    rows.sort(key=lambda r: (r[3], r[4]))
    return rows


def sample_name(subj, post):
    return "S%02d_posture%02d.bin" % (subj, post)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# ---------------------------------------------------------------- decoder A
_DIGITS = frozenset(b"0123456789")


def decode_a(data):
    """Return (array('H') of frame-major values, n_frames). Raises ValueError."""
    lines = data.split(b"\n")
    if lines and lines[-1] == b"":
        lines.pop()
    out = array.array("H")
    for i, raw in enumerate(lines):
        line = raw[:-1] if raw.endswith(b"\r") else raw
        line = line.rstrip(b"\t ")
        if not line:
            raise ValueError("empty line %d" % i)
        toks = line.split(b"\t")
        if len(toks) != NSENS:
            raise ValueError("line %d has %d tokens, expected %d" % (i, len(toks), NSENS))
        vals = []
        for t in toks:
            if not t or not _DIGITS.issuperset(t):
                raise ValueError("line %d has non-integer token %r" % (i, t[:20]))
            v = int(t)
            if v > 65535:
                raise ValueError("line %d value %d exceeds uint16" % (i, v))
            vals.append(v)
        out.extend(vals)
    return out, len(lines)


def to_le_bytes(arr):
    a = array.array("H", arr)
    if sys.byteorder != "little":
        a.byteswap()
    return a.tobytes()


# ---------------------------------------------------------------- decoder B
_LINE_RE = re.compile(rb"^((?:[0-9]+\t){2047}[0-9]+)[\t ]*\r?$")


def decode_b(data):
    """Independent decoder: returns (le_bytes, frames as list of tuples)."""
    text_lines = data.split(b"\n")
    if text_lines[-1] == b"":
        text_lines = text_lines[:-1]
    else:
        pass  # a missing final newline is tolerated, same as decoder A
    parts = []
    frames = []
    for i, ln in enumerate(text_lines):
        m = _LINE_RE.match(ln)
        if not m:
            raise ValueError("line %d does not match 2048 unsigned integers" % i)
        vals = tuple(map(int, m.group(1).split(b"\t")))
        if max(vals) > 65535:
            raise ValueError("line %d value exceeds uint16" % i)
        parts.append(struct.pack("<%dH" % NSENS, *vals))
        frames.append(vals)
    if not frames:
        raise ValueError("no frames")
    return b"".join(parts), frames


# ---------------------------------------------------------------- statistics
def stats_a(arr, n_frames):
    n = len(arr)
    zeros = arr.count(0)
    distinct = len(set(arr))
    mn, mx = min(arr), max(arr)
    over255 = sum(1 for v in arr if v > 255)
    over1000 = sum(1 for v in arr if v > 1000)
    scrambled = []
    dup = 0
    prev = None
    for k in range(n_frames):
        fr = arr[k * NSENS:(k + 1) * NSENS]
        c = sum(1 for v in fr if v and not (v & 0xFF))
        if c >= SCRAMBLE_MIN_COUNT:
            scrambled.append(k)
        if prev is not None and fr == prev:
            dup += 1
        prev = fr
    return dict(value_count=n, frames=n_frames, min=mn, max=mx, zeros=zeros,
                zero_fraction=round(zeros / n, 6), distinct_values=distinct,
                values_over_255=over255, values_over_1000=over1000,
                scrambled_frames=scrambled, duplicate_consecutive_frames=dup)


def degenerate_reason(st):
    if st["frames"] < MIN_FRAMES or st["frames"] > MAX_FRAMES:
        return "frame count %d outside [%d, %d]" % (st["frames"], MIN_FRAMES, MAX_FRAMES)
    if st["min"] == st["max"]:
        return "constant sample"
    if st["distinct_values"] < 50:
        return "only %d distinct values" % st["distinct_values"]
    if st["zero_fraction"] > 0.90:
        return "zero fraction %.3f > 0.90 (mat unloaded)" % st["zero_fraction"]
    if st["duplicate_consecutive_frames"] > 0.10 * st["frames"]:
        return "%d consecutive duplicate frames (> 10%%)" % st["duplicate_consecutive_frames"]
    if len(st["scrambled_frames"]) > 0.10 * st["frames"]:
        return "%d scrambled frames (> 10%%)" % len(st["scrambled_frames"])
    return None


def stats_b(frames):
    flat = [v for fr in frames for v in fr]
    n = len(flat)
    zeros = sum(1 for v in flat if v == 0)
    scrambled = [k for k, fr in enumerate(frames)
                 if sum(1 for v in fr if v != 0 and v % 256 == 0) >= SCRAMBLE_MIN_COUNT]
    dup = sum(1 for k in range(1, len(frames)) if frames[k] == frames[k - 1])
    return dict(value_count=n, frames=len(frames), min=min(flat), max=max(flat), zeros=zeros,
                zero_fraction=round(zeros / n, 6), distinct_values=len(set(flat)),
                values_over_255=sum(1 for v in flat if v > 255),
                values_over_1000=sum(1 for v in flat if v > 1000),
                scrambled_frames=scrambled, duplicate_consecutive_frames=dup)


# ---------------------------------------------------------------- selftest
def selftest():
    import random
    rng = random.Random(12345)

    def frame(scale=200, scramble=False):
        vals = []
        for i in range(NSENS):
            v = 0 if rng.random() < 0.33 else rng.randint(1, scale)
            if scramble and v:
                v = (v & 0xF) << 8
            vals.append(v)
        return vals

    def render(frames, eol=b"\r\n", trail=b"\t", final=True):
        lines = [b"\t".join(str(v).encode() for v in fr) + trail for fr in frames]
        return eol.join(lines) + (eol if final else b"")

    base = [frame() for _ in range(25)]
    base[1] = frame(scramble=True)
    base[3][0] = 65535
    base[4][5] = 3840
    expect = struct.pack("<%dH" % (NSENS * len(base)), *[v for fr in base for v in fr])
    positives = {
        "crlf_trailing_tab": render(base),
        "lf_no_trailing": render(base, eol=b"\n", trail=b""),
        "no_final_newline": render(base, final=False),
        "trailing_spaces": render(base, trail=b" \t "),
    }
    for name, data in positives.items():
        arr, nf = decode_a(data)
        la = to_le_bytes(arr)
        lb, frs = decode_b(data)
        if la != expect or lb != expect or nf != 25 or len(frs) != 25:
            die("selftest positive %s: decoders disagree" % name)
        sa, sb = stats_a(arr, nf), stats_b(frs)
        if sa != sb:
            die("selftest positive %s: stats disagree %r vs %r" % (name, sa, sb))
        if sa["scrambled_frames"] != [1] or sa["max"] != 65535:
            die("selftest positive %s: unexpected stats %r" % (name, sa))
        if degenerate_reason(sa) is not None:
            die("selftest positive %s flagged degenerate" % name)

    def mutate(fn):
        fr = [list(x) for x in base]
        lines = [b"\t".join(str(v).encode() for v in f) + b"\t" for f in fr]
        lines = fn(lines)
        return b"\r\n".join(lines) + b"\r\n"

    negatives = {
        "short_line": lambda L: L[:2] + [L[2].rsplit(b"\t", 2)[0]] + L[3:],
        "long_line": lambda L: L[:2] + [L[2] + b"7"] + L[3:],
        "negative": lambda L: L[:2] + [b"-" + L[2]] + L[3:],
        "decimal": lambda L: L[:2] + [b"1.5" + L[2][L[2].index(b"\t"):]] + L[3:],
        "too_big": lambda L: L[:2] + [b"65536" + L[2][L[2].index(b"\t"):]] + L[3:],
        "empty_interior": lambda L: L[:2] + [b""] + L[2:],
        "alpha": lambda L: L[:2] + [b"NaN" + L[2][L[2].index(b"\t"):]] + L[3:],
        "double_tab": lambda L: L[:2] + [L[2].replace(b"\t", b"\t\t", 1)] + L[3:],
        "plus_sign": lambda L: L[:2] + [b"+3" + L[2][L[2].index(b"\t"):]] + L[3:],
    }
    for name, fn in negatives.items():
        data = mutate(fn)
        for dec in (decode_a, decode_b):
            try:
                dec(data)
            except ValueError:
                continue
            die("selftest negative %s accepted by %s" % (name, dec.__name__))
    # degeneracy rules
    const = [[7] * NSENS for _ in range(25)]
    arr, nf = decode_a(render(const))
    if degenerate_reason(stats_a(arr, nf)) is None:
        die("selftest: constant sample not flagged")
    few = base[:5]
    arr, nf = decode_a(render(few))
    if degenerate_reason(stats_a(arr, nf)) is None:
        die("selftest: short sample not flagged")
    dup = [base[0]] * 25
    arr, nf = decode_a(render(dup))
    if degenerate_reason(stats_a(arr, nf)) is None:
        die("selftest: duplicated frames not flagged")
    print("selftest ok positives=%d negatives=%d degeneracy=3" % (len(positives), len(negatives)))


# ---------------------------------------------------------------- commands
def cmd_resources(_a):
    for rel, size, sha, _s, _p in load_resources():
        print(rel, size, sha)


def cmd_check_downloads(a):
    rows = load_resources()
    total = 0
    for rel, size, sha, _s, _p in rows:
        path = os.path.join(a.download_dir, rel)
        if not os.path.isfile(path) or os.path.getsize(path) != size:
            die("missing or wrong-size download %s" % rel)
        if sha256_file(path) != sha:
            die("sha256 mismatch %s" % rel)
        with open(path, "rb") as f:
            data = f.read()
        try:
            _arr, nf = decode_a(data)
        except ValueError as e:
            die("%s: %s" % (rel, e))
        if not MIN_FRAMES <= nf <= MAX_FRAMES:
            die("%s: %d frames outside [%d, %d]" % (rel, nf, MIN_FRAMES, MAX_FRAMES))
        total += size
    print("downloads_ok files=%d bytes=%d" % (len(rows), total))


def cmd_build(a):
    rows = load_resources()
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(os.path.dirname(a.index), exist_ok=True)
    os.makedirs(os.path.dirname(a.stats), exist_ok=True)
    for name in os.listdir(out_dir):
        if name.endswith(".bin") or name.endswith(".tmp"):
            os.remove(os.path.join(out_dir, name))
    index_rows = []
    per_file = []
    agg = hashlib.sha256()
    tot = dict(values=0, bytes=0, zeros=0, frames=0, over255=0, over1000=0, scrambled=0, dup=0)
    gmin, gmax = 65535, 0
    for rel, size, sha, subj, post in rows:
        path = os.path.join(a.download_dir, rel)
        with open(path, "rb") as f:
            data = f.read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            die("%s: size/sha256 mismatch against pin" % rel)
        try:
            arr, nf = decode_a(data)
        except ValueError as e:
            die("%s: %s" % (rel, e))
        st = stats_a(arr, nf)
        why = degenerate_reason(st)
        if why:
            die("%s: degenerate: %s" % (rel, why))
        payload = to_le_bytes(arr)
        name = sample_name(subj, post)
        dst = os.path.join(out_dir, name)
        with open(dst + ".tmp", "wb") as f:
            f.write(payload)
        os.replace(dst + ".tmp", dst)
        psha = hashlib.sha256(payload).hexdigest()
        agg.update(psha.encode())
        rel_sample = os.path.relpath(dst, a.data_root)
        index_rows.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel_sample,
            numeric_kind="uint", bit_width=16, endianness="little",
            element_size_bytes=2, sample_size_bytes=len(payload), value_count=len(arr),
            shape=[nf, ROWS, COLS], axes=["frame_1hz", "mat_row_64", "mat_col_32"],
            subject="S%d" % subj, posture=post, frames=nf,
            min=st["min"], max=st["max"], zero_fraction=st["zero_fraction"],
            sha256=psha, source_path=rel, source_sha256=sha))
        per_file.append(dict(source=rel, frames=nf, min=st["min"], max=st["max"],
                             zero_fraction=st["zero_fraction"], distinct_values=st["distinct_values"],
                             values_over_1000=st["values_over_1000"],
                             scrambled_frames=st["scrambled_frames"],
                             duplicate_consecutive_frames=st["duplicate_consecutive_frames"]))
        tot["values"] += len(arr)
        tot["bytes"] += len(payload)
        tot["zeros"] += st["zeros"]
        tot["frames"] += nf
        tot["over255"] += st["values_over_255"]
        tot["over1000"] += st["values_over_1000"]
        tot["scrambled"] += len(st["scrambled_frames"])
        tot["dup"] += st["duplicate_consecutive_frames"]
        gmin, gmax = min(gmin, st["min"]), max(gmax, st["max"])
    if tot["scrambled"] > 0.05 * tot["frames"]:
        die("scrambled frames %d exceed 5%% of %d frames" % (tot["scrambled"], tot["frames"]))
    with open(a.index + ".tmp", "w") as f:
        for r in index_rows:
            f.write(json.dumps(r, sort_keys=True) + "\n")
    os.replace(a.index + ".tmp", a.index)
    sizes = sorted(r["value_count"] for r in index_rows)
    median = sizes[len(sizes) // 2] if len(sizes) % 2 else (sizes[len(sizes) // 2 - 1] + sizes[len(sizes) // 2]) / 2
    summary = dict(dataset_id=DATASET_ID, series_id=SERIES_ID, samples=len(index_rows),
                   frames=tot["frames"], values=tot["values"], bytes=tot["bytes"],
                   median_values_per_sample=median, min=gmin, max=gmax,
                   zero_fraction=round(tot["zeros"] / tot["values"], 6),
                   fraction_over_255=round(tot["over255"] / tot["values"], 6),
                   values_over_1000=tot["over1000"],
                   scrambled_frames_total=tot["scrambled"],
                   files_with_scrambled_frames=sum(1 for p in per_file if p["scrambled_frames"]),
                   duplicate_consecutive_frames_total=tot["dup"],
                   aggregate_sha256=agg.hexdigest())
    with open(a.stats + ".tmp", "w") as f:
        json.dump(dict(summary=summary, per_file=per_file), f, indent=1, sort_keys=True)
    os.replace(a.stats + ".tmp", a.stats)
    print("build_summary " + json.dumps(summary, sort_keys=True))


def cmd_verify(a):
    rows = load_resources()
    out_dir = os.path.join(a.samples_dir, SERIES_ID)
    with open(a.index) as f:
        idx = [json.loads(l) for l in f if l.strip()]
    if len(idx) != len(rows):
        die("index has %d rows, expected %d" % (len(idx), len(rows)))
    expected_names = {sample_name(s, p) for _, _, _, s, p in rows}
    present = {n for n in os.listdir(out_dir)}
    if present != expected_names:
        die("sample dir mismatch: extra=%s missing=%s" % (sorted(present - expected_names)[:5],
                                                          sorted(expected_names - present)[:5]))
    agg = hashlib.sha256()
    tot_bytes = tot_vals = tot_frames = tot_scr = 0
    for (rel, size, sha, subj, post), r in zip(rows, idx):
        path = os.path.join(a.download_dir, rel)
        with open(path, "rb") as f:
            data = f.read()
        if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
            die("%s: download no longer matches pin" % rel)
        try:
            le, frames = decode_b(data)
        except ValueError as e:
            die("%s: %s" % (rel, e))
        st = stats_b(frames)
        why = degenerate_reason(st)
        if why:
            die("%s: degenerate: %s" % (rel, why))
        spath = os.path.join(out_dir, sample_name(subj, post))
        with open(spath, "rb") as f:
            got = f.read()
        if got != le:
            die("%s: sample bytes differ from independent re-decode" % spath)
        back = struct.unpack("<%dH" % (len(got) // 2), got)
        if min(back) != st["min"] or max(back) != st["max"]:
            die("%s: stored min/max mismatch" % spath)
        want = dict(dataset_id=DATASET_ID, series_id=SERIES_ID,
                    sample_path=os.path.relpath(spath, a.data_root),
                    numeric_kind="uint", bit_width=16, endianness="little",
                    element_size_bytes=2, sample_size_bytes=len(got),
                    value_count=len(got) // 2, shape=[st["frames"], ROWS, COLS],
                    subject="S%d" % subj, posture=post, frames=st["frames"],
                    min=st["min"], max=st["max"], zero_fraction=st["zero_fraction"],
                    sha256=hashlib.sha256(got).hexdigest(), source_path=rel, source_sha256=sha)
        for k, v in want.items():
            if r.get(k) != v:
                die("%s: index field %s=%r, expected %r" % (rel, k, r.get(k), v))
        if st["value_count"] != st["frames"] * NSENS:
            die("%s: value count not frames x 2048" % rel)
        agg.update(want["sha256"].encode())
        tot_bytes += len(got)
        tot_vals += len(got) // 2
        tot_frames += st["frames"]
        tot_scr += len(st["scrambled_frames"])
    if tot_scr > 0.05 * tot_frames:
        die("scrambled frames %d exceed 5%% of frames" % tot_scr)
    with open(a.stats) as f:
        summ = json.load(f)["summary"]
    for k, v in (("samples", len(idx)), ("values", tot_vals), ("bytes", tot_bytes),
                 ("frames", tot_frames), ("scrambled_frames_total", tot_scr),
                 ("aggregate_sha256", agg.hexdigest())):
        if summ.get(k) != v:
            die("stats summary %s=%r, re-derived %r" % (k, summ.get(k), v))
    with open(a.manifest, "rb") as f:
        man = tomllib.load(f)
    ser = [s for s in man["series"] if s["id"] == SERIES_ID]
    if len(ser) != 1:
        die("manifest lacks series %s" % SERIES_ID)
    if ser[0]["sample_count"] != len(idx) or ser[0]["total_size_bytes"] != tot_bytes:
        die("manifest totals sample_count=%r total_size_bytes=%r, realized %d / %d"
            % (ser[0]["sample_count"], ser[0]["total_size_bytes"], len(idx), tot_bytes))
    vals = sorted(r["value_count"] for r in idx)
    med = vals[len(vals) // 2]
    if tot_vals < 10000 or med < 1000:
        die("below acceptance floor")
    print("verify ok samples=%d frames=%d values=%d bytes=%d scrambled_frames=%d aggregate_sha256=%s"
          % (len(idx), tot_frames, tot_vals, tot_bytes, tot_scr, agg.hexdigest()))


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("resources")
    sub.add_parser("selftest")
    c = sub.add_parser("check-downloads")
    c.add_argument("--download-dir", required=True)
    for name in ("build", "verify"):
        b = sub.add_parser(name)
        b.add_argument("--download-dir", required=True)
        b.add_argument("--samples-dir", required=True)
        b.add_argument("--index", required=True)
        b.add_argument("--stats", required=True)
        b.add_argument("--data-root", required=True)
        if name == "verify":
            b.add_argument("--manifest", required=True)
    a = p.parse_args()
    {"resources": cmd_resources, "selftest": lambda _a: selftest(),
     "check-downloads": cmd_check_downloads, "build": cmd_build, "verify": cmd_verify}[a.cmd](a)


if __name__ == "__main__":
    main()
