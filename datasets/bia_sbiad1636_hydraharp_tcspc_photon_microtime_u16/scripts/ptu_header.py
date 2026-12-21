"""PicoQuant PTU (PQTTTR) tagged-header parser and acquisition-regime checks.

Pure standard library. Used by download (payload validation) and build.
verify.sh uses its own independent parser (scripts/verify_samples.py).

PTU layout: 8-byte magic 'PQTTTR\\0\\0', 8-byte version string, then 48-byte
tag records (32-byte NUL-padded ident, int32 index, uint32 type, 8-byte value).
Types 0x4001FFFF (ANSI string), 0x4002FFFF (wide string) and 0xFFFFFFFF
(binary blob) carry the byte length in the value field and that many bytes
follow the tag. The header ends with the tag 'Header_End'; little-endian
uint32 TTTR records follow immediately.
"""
import struct

MAGIC = b"PQTTTR\0\0"
TY_EMPTY8 = 0xFFFF0008
TY_BOOL8 = 0x00000008
TY_INT8 = 0x10000008
TY_BITSET64 = 0x11000008
TY_COLOR8 = 0x12000008
TY_FLOAT8 = 0x20000008
TY_TDATETIME = 0x21000008
TY_FLOAT8ARRAY = 0x2001FFFF
TY_ANSISTRING = 0x4001FFFF
TY_WIDESTRING = 0x4002FFFF
TY_BINARYBLOB = 0xFFFFFFFF
VARLEN = {TY_FLOAT8ARRAY, TY_ANSISTRING, TY_WIDESTRING, TY_BINARYBLOB}

HYDRAHARP_V2_T3 = 0x01010304
EXPECTED_RESOLUTION = 1e-12
EXPECTED_SYNC_HZ = 32_000_000
# Routing channel 0 = HydraHarp detector input 1 (module 2, cable offset 320 ps):
# the higher-count Tau-SPAD of the mVenus/YFP donor band on this LSM780 setup.
KEPT_CHANNEL = 0
EXPECTED_CH0_OFFSET = 320
EXPECTED_CH0_MODULE = 2
MAX_HEADER_BYTES = 1 << 20


def parse_header(buf):
    """Return (tags, data_offset). tags maps (ident, index) -> value."""
    if buf[:8] != MAGIC:
        raise ValueError("missing PQTTTR magic")
    off = 16
    tags = {}
    while True:
        if off + 48 > len(buf):
            raise ValueError("truncated PTU header")
        ident = buf[off:off + 32].split(b"\0", 1)[0].decode("latin1")
        idx, typ = struct.unpack_from("<iI", buf, off + 32)
        raw = buf[off + 40:off + 48]
        off += 48
        if typ in VARLEN:
            (n,) = struct.unpack("<q", raw)
            if n < 0 or off + n > len(buf):
                raise ValueError(f"bad var-length tag {ident}")
            payload = bytes(buf[off:off + n])
            off += n
            if typ == TY_ANSISTRING:
                val = payload.split(b"\0", 1)[0].decode("latin1")
            elif typ == TY_WIDESTRING:
                val = payload.decode("utf-16-le", "replace").split("\0", 1)[0]
            else:
                val = payload
        elif typ in (TY_FLOAT8, TY_TDATETIME):
            (val,) = struct.unpack("<d", raw)
        else:
            (val,) = struct.unpack("<q", raw)
        tags[(ident, idx)] = val
        if ident == "Header_End":
            return tags, off
        if off > MAX_HEADER_BYTES:
            raise ValueError("PTU header exceeds 1 MiB without Header_End")


def regime_errors(tags, data_offset, file_size):
    """List of reasons this PTU is outside the pinned acquisition regime."""
    errs = []

    def get(name, idx=-1):
        return tags.get((name, idx))

    if get("HW_Type") != "HydraHarp":
        errs.append(f"HW_Type={get('HW_Type')!r}")
    if get("Measurement_Mode") != 3:
        errs.append(f"Measurement_Mode={get('Measurement_Mode')} (want 3 = T3)")
    if get("TTResultFormat_TTTRRecType") != HYDRAHARP_V2_T3:
        errs.append(f"TTTRRecType={get('TTResultFormat_TTTRRecType')} (want 0x01010304)")
    if get("TTResultFormat_BitsPerRecord") != 32:
        errs.append("BitsPerRecord != 32")
    res = get("MeasDesc_Resolution")
    if not isinstance(res, float) or abs(res - EXPECTED_RESOLUTION) > 1e-15:
        errs.append(f"MeasDesc_Resolution={res}")
    sync = get("TTResult_SyncRate")
    if not isinstance(sync, int) or abs(sync - EXPECTED_SYNC_HZ) > 10_000:
        errs.append(f"TTResult_SyncRate={sync}")
    if get("ImgHdr_PixX") != 256 or get("ImgHdr_PixY") != 256:
        errs.append("image is not 256x256")
    if get("HWInpChan_Offset", KEPT_CHANNEL) != EXPECTED_CH0_OFFSET:
        errs.append(f"HWInpChan_Offset[0]={get('HWInpChan_Offset', KEPT_CHANNEL)} (want 320)")
    if get("HWInpChan_ModuleIdx", KEPT_CHANNEL) != EXPECTED_CH0_MODULE:
        errs.append(f"HWInpChan_ModuleIdx[0]={get('HWInpChan_ModuleIdx', KEPT_CHANNEL)} (want 2)")
    if get("HWInpChan_Enabled", KEPT_CHANNEL) in (0, None):
        errs.append("input channel 0 not enabled")
    nrec = get("TTResult_NumberOfRecords")
    if not isinstance(nrec, int) or data_offset + 4 * nrec != file_size:
        errs.append(f"size mismatch: header {data_offset} + 4*{nrec} != {file_size}")
    return errs


def read_header_file(path):
    with open(path, "rb") as fh:
        head = fh.read(MAX_HEADER_BYTES)
    return parse_header(head)
