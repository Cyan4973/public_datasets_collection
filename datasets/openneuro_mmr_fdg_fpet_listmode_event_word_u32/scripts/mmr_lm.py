#!/usr/bin/env python3
"""Siemens Biograph mMR PETLINK 32-bit listmode helpers (pure stdlib).

Subcommands
  selftest                          synthetic decoder/validator test
  pins                              print the pinned acquisitions
  check-license DESC_JSON           OpenNeuro ds003397 dataset_description.json
  check-header DCM BF_SIZE [JSON]   listmode.dcm Interfile (+ BIDS sidecar)
  check-window WINDOW_BIN           semantic check of one fetched byte window
  build --download-dir D --data-root R

PETLINK 32-bit listmode word (Siemens "PETLINK bin address" v3.6, as stated in
the Interfile header embedded in every listmode.dcm):
  bit 31 = 0  coincidence event word
      bit 30      1 = prompt, 0 = delayed coincidence
      bits 0-29   span-1 sinogram bin address
                  (< projections * views * sum(segment table) = 344*252*4084)
  bit 31 = 1  tag word, class = bits 31-29
      100 (0x8/0x9)  elapsed-time tag, bits 0-28 = milliseconds
      101 (0xA/0xB)  dead-time / singles tag
      110 (0xC/0xD)  gantry / motion tag
      111 (0xE/0xF)  patient-monitoring / control tag
Only event words are emitted, unchanged, in file (arrival) order.
"""
import array
import hashlib
import json
import os
import re
import struct
import sys

DATASET_ID = "openneuro_mmr_fdg_fpet_listmode_event_word_u32"
SERIES_ID = "event_word_u32"
OPENNEURO = "ds003397"
WINDOW_OFFSET = 4294967296          # 4 GiB, word aligned, identical for every acquisition
WINDOW_LENGTH = 16777216            # 16 MiB = 4,194,304 words
N_PROJ, N_VIEWS, N_SINO = 344, 252, 4084
N_BINS = N_PROJ * N_VIEWS * N_SINO  # 354,033,792
MIN_EVENT_WORDS = 3_900_000         # of 4,194,304 words in the window
PROMPT_FRACTION_RANGE = (0.55, 0.90)
TAG_CLASSES = {4: "time", 5: "deadtime_singles", 6: "gantry", 7: "control"}

HERE = os.path.dirname(os.path.abspath(__file__))
PINS = os.path.join(HERE, "pins.tsv")


class Reject(Exception):
    pass


def load_pins():
    rows = []
    with open(PINS) as fh:
        for line in fh:
            if not line.strip() or line.startswith("#"):
                continue
            subj, group, bf_size, bf_etag, dcm_size, dcm_md5, json_size, json_md5 = line.rstrip("\n").split("\t")
            rows.append(dict(subject=subj, group=group, bf_size=int(bf_size), bf_etag=bf_etag,
                             dcm_size=int(dcm_size), dcm_md5=dcm_md5,
                             json_size=int(json_size), json_md5=json_md5))
    return rows


def stem(subject):
    return f"{subject}_run-001_listmode"


def source_key(subject, ext):
    return f"{OPENNEURO}/sourcedata/{subject}/pet/{stem(subject)}.{ext}"


def window_name(subject):
    return f"{stem(subject)}.off{WINDOW_OFFSET}.len{WINDOW_LENGTH}.bin"


# ---------------------------------------------------------------- metadata

def check_license(path):
    with open(path, "rb") as fh:
        d = json.loads(fh.read().decode("utf-8"))
    if d.get("License") != "CC0":
        raise Reject(f"dataset_description License is {d.get('License')!r}, expected 'CC0'")
    if d.get("Name") != "Monash DaCRA fPET-fMRI":
        raise Reject(f"dataset_description Name is {d.get('Name')!r}")
    return f"license OK: {d.get('Name')} License={d['License']} DOI={d.get('DatasetDOI')}"


def parse_interfile(dcm_bytes):
    # The first embedded Interfile block is the PETLINK bin-address header; a
    # second block (sinogram main header) follows.  Some scanner software
    # builds write "key :=value" (space before ":="), e.g. ds003397 sub-12.
    starts = [m.start() for m in re.finditer(rb"!INTERFILE\s*:=", dcm_bytes)]
    if not starts:
        raise Reject("no embedded Interfile header in listmode.dcm")
    i = starts[0]
    j = starts[1] if len(starts) > 1 else i + 20000
    text = dcm_bytes[i:j].decode("latin-1")
    kv = {}
    for line in text.splitlines():
        if ":=" in line:
            k, v = line.split(":=", 1)
            kv.setdefault(k.strip().lower(), v.strip())
    return kv, text


def check_header(dcm_path, bf_size, json_path=None):
    with open(dcm_path, "rb") as fh:
        dcm = fh.read()
    if dcm[128:132] != b"DICM":
        raise Reject("listmode.dcm lacks the DICM preamble")
    for token in (b"Biograph_mMR", b"PET_LISTMODE"):
        if token not in dcm:
            raise Reject(f"listmode.dcm does not mention {token.decode()}")
    kv, _ = parse_interfile(dcm)
    want = {
        "%sms-mi header name space": "PETLINK bin address",
        "isotope name": "F-18",
        "data format": "CoincidenceList",
        "%lm event and tag words format (bits)": "32",
        "%timing tagwords interval (msec)": "1",
        "%axial compression": "1",
        "%number of projections": str(N_PROJ),
        "%number of views": str(N_VIEWS),
        "%number of tof time bins": "1",
    }
    for k, v in want.items():
        if kv.get(k) != v:
            raise Reject(f"Interfile {k!r} = {kv.get(k)!r}, expected {v!r}")
    # Older software build (sub-12, 2018-05) spells the tracer out in full.
    if (kv.get("radiopharmaceutical") or "").lower() not in ("fdg", "fluorodeoxyglucose"):
        raise Reject(f"Interfile radiopharmaceutical = {kv.get('radiopharmaceutical')!r}, expected FDG")
    seg = kv.get("%segment table", "")
    nums = [int(x) for x in re.findall(r"\d+", seg)]
    if sum(nums) != N_SINO or len(nums) != int(kv.get("%number of segments", "0")):
        raise Reject(f"segment table sums to {sum(nums)} over {len(nums)} segments, expected {N_SINO}")
    words = int(kv.get("%total listmode word counts", "0"))
    if words * 4 != bf_size:
        raise Reject(f"Interfile word count {words} x 4 != pinned .bf size {bf_size}")
    if (WINDOW_OFFSET + WINDOW_LENGTH) > bf_size:
        raise Reject("window exceeds file size")
    msg = f"header OK: words={words} duration_s={kv.get('image duration (sec)')} bins={N_BINS}"
    if json_path:
        with open(json_path, "rb") as fh:
            j = json.loads(fh.read().decode("utf-8"))
        if j.get("ManufacturersModelName") != "Biograph_mMR":
            raise Reject(f"sidecar model {j.get('ManufacturersModelName')!r}")
        if j.get("TracerName") != "FDG" or j.get("TracerRadionuclide") != "F18":
            raise Reject(f"sidecar tracer {j.get('TracerName')!r}/{j.get('TracerRadionuclide')!r}")
        if "PET_LISTMODE" not in (j.get("ImageType") or []):
            raise Reject(f"sidecar ImageType {j.get('ImageType')!r}")
        msg += " sidecar=Biograph_mMR/FDG/PET_LISTMODE"
    else:
        msg += " sidecar=absent (Interfile only)"
    return msg


# ---------------------------------------------------------------- words

def read_words(raw):
    if len(raw) % 4:
        raise Reject(f"window length {len(raw)} not a multiple of 4")
    a = array.array("I")
    if a.itemsize != 4:
        raise RuntimeError("array 'I' is not 32-bit on this platform")
    a.frombytes(raw)
    if sys.byteorder != "little":
        a.byteswap()
    return a


def analyse(raw):
    """Split one window into event words (kept, order preserved) and tag stats."""
    a = read_words(raw)
    events = array.array("I", [w for w in a if w < 0x80000000])
    tags = [w for w in a if w >= 0x80000000]
    tag_counts = {name: 0 for name in TAG_CLASSES.values()}
    ms = []
    for w in tags:
        c = w >> 29
        tag_counts[TAG_CLASSES[c]] += 1
        if c == 4:
            ms.append(w & 0x1FFFFFFF)
    n_prompt = sum(1 for w in events if w & 0x40000000)
    addr_max = max((w & 0x3FFFFFFF) for w in events) if events else -1
    addr_min = min((w & 0x3FFFFFFF) for w in events) if events else -1
    return dict(events=events, n_words=len(a), n_events=len(events), n_prompts=n_prompt,
                tag_counts=tag_counts, ms=ms, addr_min=addr_min, addr_max=addr_max)


def validate(st):
    n = st["n_events"]
    if n < MIN_EVENT_WORDS:
        raise Reject(f"only {n} event words in window (< {MIN_EVENT_WORDS})")
    if st["addr_max"] >= N_BINS:
        raise Reject(f"bin address {st['addr_max']} >= {N_BINS}")
    pf = st["n_prompts"] / n
    lo, hi = PROMPT_FRACTION_RANGE
    if not lo <= pf <= hi:
        raise Reject(f"prompt fraction {pf:.4f} outside [{lo}, {hi}]")
    ms = st["ms"]
    if not ms:
        raise Reject("no elapsed-time tag in window")
    if any(b <= a for a, b in zip(ms, ms[1:])):
        raise Reject("elapsed-time tags not strictly increasing")
    return pf


def check_window(path):
    with open(path, "rb") as fh:
        raw = fh.read()
    if len(raw) != WINDOW_LENGTH:
        raise Reject(f"window has {len(raw)} bytes, expected {WINDOW_LENGTH}")
    st = analyse(raw)
    pf = validate(st)
    ms = st["ms"]
    return (f"window OK: events={st['n_events']} prompt_fraction={pf:.4f} addr_max={st['addr_max']} "
            f"tags={st['tag_counts']} ms={ms[0]}..{ms[-1]} gaps={ms[-1] - ms[0] + 1 - len(ms)}")


# ---------------------------------------------------------------- build

def build(download_dir, data_root):
    pins = load_pins()
    meta = os.path.join(download_dir, "meta")
    wins = os.path.join(download_dir, "windows")
    print(check_license(os.path.join(meta, "dataset_description.json")))
    out_dir = os.path.join(data_root, "samples", DATASET_ID, SERIES_ID)
    idx_dir = os.path.join(data_root, "index", DATASET_ID)
    os.makedirs(out_dir, exist_ok=True)
    os.makedirs(idx_dir, exist_ok=True)
    for f in os.listdir(out_dir):
        if f.endswith(".bin"):
            os.remove(os.path.join(out_dir, f))
    rows = []
    total = 0
    for p in pins:
        s = p["subject"]
        jpath = os.path.join(meta, stem(s) + ".json") if p["json_size"] else None
        print(s, check_header(os.path.join(meta, stem(s) + ".dcm"), p["bf_size"], jpath))
        wpath = os.path.join(wins, window_name(s))
        with open(wpath, "rb") as fh:
            raw = fh.read()
        if len(raw) != WINDOW_LENGTH:
            raise Reject(f"{s}: window has {len(raw)} bytes")
        st = analyse(raw)
        pf = validate(st)
        ev = st["events"]
        if sys.byteorder != "little":
            ev.byteswap()
        payload = ev.tobytes()
        name = f"{stem(s)}_off{WINDOW_OFFSET}_events.bin"
        rel = os.path.join("samples", DATASET_ID, SERIES_ID, name)
        tmp = os.path.join(data_root, rel + ".tmp")
        with open(tmp, "wb") as fh:
            fh.write(payload)
        os.replace(tmp, os.path.join(data_root, rel))
        total += len(payload)
        ms = st["ms"]
        rows.append(dict(
            dataset_id=DATASET_ID, series_id=SERIES_ID, sample_path=rel,
            numeric_kind="uint", bit_width=32, endianness="little", element_size_bytes=4,
            sample_size_bytes=len(payload), value_count=st["n_events"],
            min=min(ev), max=max(ev), sha256=hashlib.sha256(payload).hexdigest(),
            subject=s, administration_group=p["group"],
            source_url=f"https://s3.amazonaws.com/openneuro.org/{source_key(s, 'bf')}",
            source_etag=p["bf_etag"], source_size_bytes=p["bf_size"],
            window_byte_offset=WINDOW_OFFSET, window_byte_length=WINDOW_LENGTH,
            window_sha256=hashlib.sha256(raw).hexdigest(),
            window_words=st["n_words"], prompt_count=st["n_prompts"],
            prompt_fraction=round(pf, 6), bin_address_min=st["addr_min"], bin_address_max=st["addr_max"],
            tag_word_counts=st["tag_counts"], elapsed_ms_first=ms[0], elapsed_ms_last=ms[-1],
        ))
        print(f"{s}: events={st['n_events']} prompt_fraction={pf:.4f} ms={ms[0]}..{ms[-1]} "
              f"tags={st['tag_counts']} -> {rel}")
    with open(os.path.join(idx_dir, "samples.jsonl"), "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, sort_keys=True) + "\n")
    vals = sorted(r["value_count"] for r in rows)
    print(f"samples={len(rows)} total_bytes={total} total_values={sum(vals)} median_values={vals[len(vals) // 2]}")


# ---------------------------------------------------------------- selftest

def selftest():
    import random
    rng = random.Random(7)
    words, expect = [], []
    ms = 1000
    for i in range(4_000):
        if i % 500 == 0:
            words.append(0x80000000 | ms)
            ms += 1
        if i % 1333 == 0:
            words.append(0xA0000000 | i)
            words.append(0xC0000000 | 5)
            words.append(0xF0000000 | 9)
        w = (rng.random() < 0.7) << 30 | rng.randrange(N_BINS)
        words.append(w)
        expect.append(w)
    raw = struct.pack("<%dI" % len(words), *words)
    st = analyse(raw)
    assert list(st["events"]) == expect, "event order/content mismatch"
    assert st["tag_counts"] == {"time": 8, "deadtime_singles": 4, "gantry": 4, "control": 4}, st["tag_counts"]
    assert st["ms"] == list(range(1000, 1008))
    assert st["n_prompts"] == sum(1 for w in expect if w >> 30)
    # byte order: event payload must equal the little-endian packing
    assert st["events"].tobytes() == struct.pack("<%dI" % len(expect), *expect) or sys.byteorder != "little"
    global MIN_EVENT_WORDS
    saved = MIN_EVENT_WORDS
    MIN_EVENT_WORDS = 1000
    try:
        validate(st)
        bad = [
            words + [N_BINS],                                   # address out of range
            [0x80000000 | 5, 0x80000000 | 5] + expect,          # repeated ms tag
            [w & ~0x40000000 if w < 0x80000000 else w for w in words],  # no prompts
            [0x80000001] + [w | 0x40000000 if w < 0x80000000 else w for w in words],  # all prompts
            [0xF0000000] * 9000 + words,                        # fine count, but check below
        ]
        for k, b in enumerate(bad[:4]):
            try:
                validate(analyse(struct.pack("<%dI" % len(b), *b)))
            except Reject:
                continue
            raise AssertionError(f"rejection case {k} accepted")
        MIN_EVENT_WORDS = 5000
        try:
            validate(analyse(struct.pack("<%dI" % len(bad[4]), *bad[4])))
            raise AssertionError("low event count accepted")
        except Reject:
            pass
    finally:
        MIN_EVENT_WORDS = saved
    try:
        read_words(b"\x00\x01\x02")
        raise AssertionError("misaligned window accepted")
    except Reject:
        pass
    # Interfile parser on a synthetic DICOM-like blob
    seg = "{" + ", ".join(str(x) for x in [64] + [v for k in range(63, 3, -1) for v in (k, k)]) + "}"
    hdr = ("!INTERFILE:=\r\n%SMS-MI header name space:=PETLINK bin address\r\nisotope name:=F-18\r\n"
           "radiopharmaceutical:=FDG\r\ndata format:=CoincidenceList\r\n%number of TOF time bins:=1\r\n"
           "%total listmode word counts:=5000000000\r\n%LM event and tag words format (bits):=32\r\n"
           "%timing tagwords interval (msec):=1\r\n%axial compression:=1\r\n%number of projections:=344\r\n"
           "%number of views:=252\r\n%number of segments:=121\r\n%segment table:=" + seg + "\r\n%time_sync:=1\r\n")
    blob = b"\0" * 128 + b"DICM" + b"Biograph_mMR PET_LISTMODE " + hdr.encode()
    tmp = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"mmr_lm_selftest_{os.getpid()}.dcm")
    with open(tmp, "wb") as fh:
        fh.write(blob)
    try:
        check_header(tmp, 20_000_000_000)
        for bad_size in (20_000_000_004, 4_000_000_000):
            try:
                check_header(tmp, bad_size)
                raise AssertionError("bad size accepted")
            except Reject:
                pass
        with open(tmp, "wb") as fh:
            fh.write(blob.replace(b"FDG", b"PIB"))
        try:
            check_header(tmp, 20_000_000_000)
            raise AssertionError("wrong tracer accepted")
        except Reject:
            pass
    finally:
        os.remove(tmp)
    print("selftest OK")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else ""
    try:
        if cmd == "selftest":
            selftest()
        elif cmd == "pins":
            for p in load_pins():
                print("\t".join(str(p[k]) for k in ("subject", "bf_size", "bf_etag", "dcm_size", "dcm_md5",
                                                     "json_size", "json_md5")))
        elif cmd == "window":
            print(WINDOW_OFFSET, WINDOW_LENGTH)
        elif cmd == "check-license":
            print(check_license(argv[2]))
        elif cmd == "check-header":
            print(check_header(argv[2], int(argv[3]), argv[4] if len(argv) > 4 else None))
        elif cmd == "check-window":
            print(check_window(argv[2]))
        elif cmd == "build":
            a = dict(zip(argv[2::2], argv[3::2]))
            build(a["--download-dir"], a["--data-root"])
        else:
            print(__doc__)
            return 2
    except Reject as e:
        print(f"REJECT {e}")
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
