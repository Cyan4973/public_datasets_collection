"""Minimal pure-stdlib reader for the parts of an NGA CPHD 1.0.1 file this
recipe needs: the KVL file header, the XML metadata block, and the PVP
(per-vector parameter) block.

Used by discover.py (metadata probes), recipe.py (download validation and
build). verify.py deliberately re-implements the PVP decode with struct
instead of array.byteswap so the output is cross-checked by a second path.
"""

import array
import re
import sys
import xml.etree.ElementTree as ET

CPHD_VERSION = "CPHD/1.0.1"
CPHD_NS = "http://api.nsgreg.nga.mil/schema/cphd/1.0.1"
SECTION_TERMINATOR = b"\x0c\n"  # CPHD 1.0.1 header section terminator (FF LF)

# The four PVP parameters this recipe emits, and the layout every accepted file
# must declare in its own XML (offset and size in 8-byte words).
EMITTED = ("TxPos", "TxVel", "RcvPos", "RcvVel")
EXPECTED_LAYOUT = {
    "TxTime": (0, 1, "F8"),
    "TxPos": (1, 3, "X=F8;Y=F8;Z=F8;"),
    "TxVel": (4, 3, "X=F8;Y=F8;Z=F8;"),
    "RcvTime": (7, 1, "F8"),
    "RcvPos": (8, 3, "X=F8;Y=F8;Z=F8;"),
    "RcvVel": (11, 3, "X=F8;Y=F8;Z=F8;"),
}
EXPECTED_NUM_BYTES_PVP = 280
EXPECTED_SOFTWARE = "2.49.0"  # CollectionID Parameter capella_software_version


class CphdError(ValueError):
    pass


def parse_kvl(head: bytes) -> dict:
    """Parse the KVL file header from the first bytes of a CPHD file."""
    end = head.find(SECTION_TERMINATOR)
    if end < 0:
        raise CphdError("KVL header terminator not found in fetched head bytes")
    text = head[:end].decode("ascii")
    lines = text.split("\n")
    version = lines[0].strip()
    fields = {"_version": version}
    for line in lines[1:]:
        line = line.strip()
        if not line:
            continue
        m = re.fullmatch(r"([A-Z_]+) := (.*)", line)
        if not m:
            raise CphdError(f"malformed KVL line: {line!r}")
        fields[m.group(1)] = m.group(2).strip()
    for key in ("XML_BLOCK_SIZE", "XML_BLOCK_BYTE_OFFSET", "PVP_BLOCK_SIZE",
                "PVP_BLOCK_BYTE_OFFSET", "SIGNAL_BLOCK_SIZE", "SIGNAL_BLOCK_BYTE_OFFSET"):
        if key not in fields:
            raise CphdError(f"KVL header lacks {key}")
        fields[key] = int(fields[key])
    return fields


def _t(elem, path):
    found = elem.find(path, {"c": CPHD_NS})
    if found is None or found.text is None:
        raise CphdError(f"XML lacks {path}")
    return found.text.strip()


def parse_xml(xml_bytes: bytes) -> dict:
    """Extract regime and PVP layout fields from the CPHD XML block."""
    root = ET.fromstring(xml_bytes.rstrip(b"\x00"))
    if root.tag != "{%s}CPHD" % CPHD_NS:
        raise CphdError(f"unexpected XML root/namespace {root.tag}")
    out = {
        "collector": _t(root, "c:CollectionID/c:CollectorName"),
        "core_name": _t(root, "c:CollectionID/c:CoreName"),
        "collect_type": _t(root, "c:CollectionID/c:CollectType"),
        "mode_type": _t(root, "c:CollectionID/c:RadarMode/c:ModeType"),
        "domain_type": _t(root, "c:Global/c:DomainType"),
        "signal_format": _t(root, "c:Data/c:SignalArrayFormat"),
        "num_bytes_pvp": int(_t(root, "c:Data/c:NumBytesPVP")),
        "num_channels": int(_t(root, "c:Data/c:NumCPHDChannels")),
        "num_vectors": int(_t(root, "c:Data/c:Channel/c:NumVectors")),
        "num_samples": int(_t(root, "c:Data/c:Channel/c:NumSamples")),
        "pvp_array_offset": int(_t(root, "c:Data/c:Channel/c:PVPArrayByteOffset")),
        "tx_pol": _t(root, "c:Channel/c:Parameters/c:Polarization/c:TxPol"),
        "rcv_pol": _t(root, "c:Channel/c:Parameters/c:Polarization/c:RcvPol"),
        "fxc_hz": float(_t(root, "c:Channel/c:Parameters/c:FxC")),
        "tx_time1": float(_t(root, "c:Global/c:Timeline/c:TxTime1")),
        "tx_time2": float(_t(root, "c:Global/c:Timeline/c:TxTime2")),
        "collection_start": _t(root, "c:Global/c:Timeline/c:CollectionStart"),
    }
    sw = root.find("c:CollectionID/c:Parameter[@name='capella_software_version']", {"c": CPHD_NS})
    out["software_version"] = sw.text.strip() if sw is not None and sw.text else ""
    mid = root.find("c:CollectionID/c:RadarMode/c:ModeID", {"c": CPHD_NS})
    out["mode_id"] = mid.text.strip() if mid is not None and mid.text else ""
    layout = {}
    for name in EXPECTED_LAYOUT:
        layout[name] = (
            int(_t(root, f"c:PVP/c:{name}/c:Offset")),
            int(_t(root, f"c:PVP/c:{name}/c:Size")),
            _t(root, f"c:PVP/c:{name}/c:Format"),
        )
    out["layout"] = layout
    return out


def regime_problems(kvl: dict, meta: dict) -> list:
    """Return a list of reasons the file is outside the pinned regime."""
    p = []
    if kvl["_version"] != CPHD_VERSION:
        p.append(f"version {kvl['_version']}")
    if meta["collect_type"] != "MONOSTATIC":
        p.append(f"collect_type {meta['collect_type']}")
    if meta["mode_type"] != "SPOTLIGHT" or meta["mode_id"] != "SP":
        p.append(f"mode {meta['mode_type']}/{meta['mode_id'] or 'ModeID-absent'}")
    if meta["software_version"] != EXPECTED_SOFTWARE:
        p.append(f"software {meta['software_version'] or 'absent'}")
    if meta["signal_format"] != "CI4" or meta["domain_type"] != "FX":
        p.append(f"signal {meta['signal_format']}/{meta['domain_type']}")
    if (meta["tx_pol"], meta["rcv_pol"]) != ("H", "H"):
        p.append(f"pol {meta['tx_pol']}{meta['rcv_pol']}")
    if meta["num_channels"] != 1:
        p.append(f"channels {meta['num_channels']}")
    if meta["pvp_array_offset"] != 0:
        p.append(f"pvp_array_offset {meta['pvp_array_offset']}")
    if meta["num_bytes_pvp"] != EXPECTED_NUM_BYTES_PVP:
        p.append(f"num_bytes_pvp {meta['num_bytes_pvp']}")
    if meta["layout"] != EXPECTED_LAYOUT:
        p.append(f"pvp layout {meta['layout']}")
    if kvl["PVP_BLOCK_SIZE"] != meta["num_vectors"] * meta["num_bytes_pvp"]:
        p.append(f"PVP_BLOCK_SIZE {kvl['PVP_BLOCK_SIZE']} != NumVectors*NumBytesPVP")
    if not (9.0e9 < meta["fxc_hz"] < 10.5e9):
        p.append(f"FxC {meta['fxc_hz']} not X band")
    return p


def decode_pvp_words(pvp: bytes, num_bytes_pvp: int) -> array.array:
    """Return the PVP block as a flat array of native-order float64 words."""
    if len(pvp) % num_bytes_pvp or num_bytes_pvp % 8:
        raise CphdError("PVP block length not a multiple of the record size")
    words = array.array("d")
    if words.itemsize != 8:
        raise CphdError("platform double is not 8 bytes")
    words.frombytes(pvp)
    if sys.byteorder == "little":
        words.byteswap()  # CPHD is big-endian
    return words


def extract_series(words: array.array, layout: dict, words_per_record: int, n: int):
    """Interleave per pulse: positions = TxX,TxY,TxZ,RcvX,RcvY,RcvZ and
    velocities = TxVX,TxVY,TxVZ,RcvVX,RcvVY,RcvVZ. Pulse order is kept."""
    out = {}
    for series, (tx, rcv) in (("pos", ("TxPos", "RcvPos")), ("vel", ("TxVel", "RcvVel"))):
        a = array.array("d", bytes(8 * 6 * n))
        for k, name in enumerate((tx, rcv)):
            off = layout[name][0]
            for c in range(3):
                a[3 * k + c::6] = words[off + c::words_per_record]
        out[series] = a
    return out


def to_le_bytes(a: array.array) -> bytes:
    if sys.byteorder == "little":
        return a.tobytes()
    b = array.array("d", a)
    b.byteswap()
    return b.tobytes()
