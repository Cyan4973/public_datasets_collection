"""Minimal pure-stdlib reader for Vaisala/Sigmet IRIS RAW volume files.

Only what this recipe needs: header fields that identify the task and its
geometry, and per-data-type decoding of the run-length compressed rays.

Layout (IRIS Programmer's Manual, "RAW Product Format"):
  * file = sequence of 6144-byte records
  * record 0: product_hdr (structure id 27)
  * record 1: ingest_header (structure id 23)
  * records 2..: each starts with a 12-byte raw_prod_bhdr
      <h record number, <h sweep number, <h offset of first ray,
      <h ray number, <H flags, 2 spare bytes
    The remaining 6132 bytes of all records of one sweep concatenate into
    one sweep payload.
  * sweep payload: one 76-byte ingest_data_header (structure id 24) per
    recorded data type (bits_per_bin int16 @36, data_type uint16 @38), then
    16-bit little-endian run-length coded rays, cycling through the data types
    in header order:
      w & 0x8000 -> the next (w & 0x7FFF) words are literal data
      w == 1     -> end of ray
      otherwise  -> w zero words (w == 0 is unused, treated as no-op)
    A decoded ray is a 6-word header (az start, el start, az end, el end,
    number of bins, time) followed by the bin data. A ray decoded to zero
    words is a missing ray.
"""
import struct

REC = 6144
BHDR = 12
IDH = 76


def _cstr(b):
    return b.split(b"\x00", 1)[0].decode("latin1").strip()


def binary_angle_deg(u16):
    return u16 * 360.0 / 65536.0


def parse_headers(b):
    """Return identifying header fields; b must hold at least two records."""
    if len(b) < 2 * REC:
        raise ValueError("file shorter than two IRIS records")
    sid_p, _, psize = struct.unpack_from("<hhi", b, 0)
    sid_i = struct.unpack_from("<h", b, REC)[0]
    if sid_p != 27 or sid_i != 23:
        raise ValueError(f"not an IRIS RAW file (structure ids {sid_p}, {sid_i})")
    h = {}
    h["product_size"] = psize
    ic = REC + 12  # ingest_configuration
    h["sweeps_completed"] = struct.unpack_from("<h", b, ic + 82)[0]
    sec, ms, yr, mo, dy = struct.unpack_from("<iHHHH", b, ic + 88)
    h["volume_start"] = (yr, mo, dy, sec)
    h["iris_version"] = _cstr(b[ic + 124:ic + 132])
    h["hardware_site"] = _cstr(b[ic + 132:ic + 148])
    h["site"] = _cstr(b[ic + 150:ic + 166])
    tc = REC + 12 + 480  # task_configuration
    dsp = tc + 12 + 120
    mask = struct.unpack_from("<6I", b, dsp + 4)
    types = []
    for word_index, word in ((0, mask[0]), (1, mask[2]), (2, mask[3]), (3, mask[4]), (4, mask[5])):
        for bit in range(32):
            if word >> bit & 1:
                types.append(word_index * 32 + bit)
    h["mask_types"] = types
    prf, pw, mprf, _dly, _agc, nsamp = struct.unpack_from("<iiHhHh", b, dsp + 136)
    h["prf_hz"] = prf
    h["pulse_width_cus"] = pw
    h["multi_prf_mode"] = mprf
    h["samples_per_ray"] = nsamp
    rng = dsp + 320 + 320
    first_cm, last_cm, nin, nout, step_in, step_out = struct.unpack_from("<iihhii", b, rng)
    h["range"] = (first_cm, last_cm, nout, step_out)
    scan = rng + 160
    mode, res, _, nsweeps = struct.unpack_from("<HhHh", b, scan)
    h["scan_mode"] = mode
    h["angular_res_mdeg"] = res
    h["nsweeps"] = nsweeps
    els = struct.unpack_from("<40H", b, scan + 8 + 4)
    h["elevations"] = tuple(round(binary_angle_deg(e), 2) for e in els[:max(0, min(nsweeps, 40))])
    end = scan + 320 + 320
    h["task"] = _cstr(b[end + 4:end + 16])
    h["task_description"] = _cstr(b[end + 16:end + 96])
    return h


def decode_rle(words):
    """Decode a sequence of 16-bit words into a list of rays (lists of words).

    Returns (rays, trailing) where trailing is the number of words decoded
    after the last end-of-ray code (padding at the end of a sweep).
    """
    rays = []
    ray = []
    i = 0
    n = len(words)
    while i < n:
        w = words[i]
        i += 1
        if w & 0x8000:
            k = w & 0x7FFF
            if i + k > n:
                raise ValueError("literal run past end of sweep payload")
            ray.extend(words[i:i + k])
            i += k
        elif w == 1:
            rays.append(ray)
            ray = []
        elif w:
            ray.extend([0] * w)
    return rays, len(ray)


def iter_sweeps(b):
    """Yield (sweep_number, payload bytes) for each sweep in record order."""
    nrec = len(b) // REC
    if len(b) % REC:
        raise ValueError("file size is not a multiple of 6144")
    cur_no = None
    cur = None
    prev_rec = None
    for r in range(2, nrec):
        off = r * REC
        recno, sweepno = struct.unpack_from("<hh", b, off)
        if prev_rec is not None and recno != prev_rec + 1:
            raise ValueError(f"record number jump {prev_rec} -> {recno}")
        prev_rec = recno
        if sweepno != cur_no:
            if cur is not None:
                yield cur_no, bytes(cur)
            cur_no = sweepno
            cur = bytearray()
        cur += b[off + BHDR:off + REC]
    if cur is not None:
        yield cur_no, bytes(cur)


def decode_sweep(payload):
    """Return (data_headers, rays_by_type_index).

    data_headers: list of dicts with data_type, bits, rays_expected, rays_written,
    sweep_number, fixed_angle_deg.
    rays_by_type_index: list (per header) of lists of raw ray word lists.
    """
    hdrs = []
    off = 0
    while off + IDH <= len(payload):
        sid = struct.unpack_from("<h", payload, off)[0]
        if sid != 24:
            break
        sweep_no, rays_per_sweep, first_ray, expected, written, fixed = struct.unpack_from("<hhhhhH", payload, off + 24)
        bits, dtype = struct.unpack_from("<hH", payload, off + 36)
        hdrs.append(dict(data_type=dtype, bits=bits, rays_expected=expected,
                         rays_written=written, sweep_number=sweep_no,
                         fixed_angle_deg=round(binary_angle_deg(fixed), 2)))
        off += IDH
    if not hdrs:
        raise ValueError("sweep payload has no ingest_data_header")
    nw = (len(payload) - off) // 2
    words = struct.unpack_from("<%dH" % nw, payload, off)
    rays, _trailing = decode_rle(words)
    per = [[] for _ in hdrs]
    for k, ray in enumerate(rays):
        per[k % len(hdrs)].append(ray)
    return hdrs, per


def ray_bytes8(ray, nbins):
    """Return nbins one-byte values for an 8-bit ray (missing/short -> 0 fill)."""
    if len(ray) == 0:
        return bytes(nbins), "missing"
    if len(ray) < 6:
        raise ValueError("ray shorter than its 6-word header")
    nb = ray[4]
    if nb > nbins:
        raise ValueError(f"ray has {nb} bins, more than the task's {nbins}")
    body = struct.pack("<%dH" % (len(ray) - 6), *ray[6:])
    if len(body) < nb:
        body = body + bytes(nb - len(body))
    vals = body[:nb]
    if nb < nbins:
        return vals + bytes(nbins - nb), "short"
    return vals, "ok"


def extract_type8(b, data_type, nbins, nrays):
    """Decode every sweep and return (bytes in sweep,ray,bin order, stats).

    Raises ValueError if the data type is absent, not 8-bit, or if a sweep
    does not carry exactly nrays rays for it.
    """
    out = bytearray()
    stats = {"missing_rays": 0, "short_rays": 0, "sweeps": 0}
    for sweep_no, payload in iter_sweeps(b):
        hdrs, per = decode_sweep(payload)
        idx = [i for i, h in enumerate(hdrs) if h["data_type"] == data_type]
        if len(idx) != 1:
            raise ValueError(f"sweep {sweep_no}: data type {data_type} present {len(idx)} times")
        i = idx[0]
        if hdrs[i]["bits"] != 8:
            raise ValueError(f"sweep {sweep_no}: data type {data_type} has {hdrs[i]['bits']} bits")
        rays = per[i]
        if len(rays) != nrays:
            raise ValueError(f"sweep {sweep_no}: {len(rays)} rays for type {data_type}, expected {nrays}")
        for ray in rays:
            v, st = ray_bytes8(ray, nbins)
            if st == "missing":
                stats["missing_rays"] += 1
            elif st == "short":
                stats["short_rays"] += 1
            out += v
        stats["sweeps"] += 1
    return bytes(out), stats


# Pinned Munchique PRECA configuration (single-PRF era, 2022-05 onward).
PINNED = {
    "task": "PRECA",
    "site": "munchique",
    "hardware_site": "munchique",
    "iris_version": "9.0",
    "scan_mode": 4,               # PPI full
    "angular_res_mdeg": 1000,     # 1 degree rays -> 360 rays per sweep
    "nsweeps": 4,
    "elevations": (1.5, 2.4, 3.1, 5.1),
    "range": (100000, 22500000, 747, 30000),  # first bin cm, last bin cm, bins, step cm
    "prf_hz": 665,
    "pulse_width_cus": 100,
    "multi_prf_mode": 0,
    "samples_per_ray": 36,
    "mask_types": [1, 2, 3, 4, 5, 14, 16, 18, 19, 55, 71, 73],
}
NRAYS = 360
NBINS = 747
SQI_TYPE = 18  # DB_SQI


def header_matches(h, file_size=None):
    """Return (ok, reason) for the pinned PRECA configuration."""
    for k, v in PINNED.items():
        if h.get(k) != v:
            return False, f"{k}={h.get(k)!r} (want {v!r})"
    if h["sweeps_completed"] != PINNED["nsweeps"]:
        return False, f"sweeps_completed={h['sweeps_completed']}"
    if file_size is not None and h["product_size"] != file_size:
        return False, f"product_size={h['product_size']} file_size={file_size}"
    return True, ""
