#!/usr/bin/env python3
"""Extract the PHIDP moment of every sweep of one FMI Korpo ODIM_H5 PVOL file
as raw little-endian uint16 codes (sweeps concatenated in dataset1..N order,
each sweep nrays x nbins row-major as stored)."""
from __future__ import annotations

import struct

from odim_h5 import BytesSource, H5Error, H5File

# (elangle deg, nrays, nbins) of dataset1..dataset13 of the :15-slot task.
EXPECTED_SIG = (
    (0.5, 360, 500), (0.7, 360, 500), (1.5, 360, 500), (3.0, 360, 500),
    (5.0, 360, 459), (9.0, 360, 256), (2.0, 360, 248), (7.0, 360, 248),
    (11.0, 360, 210), (15.0, 360, 155), (25.0, 360, 95), (45.0, 360, 57),
    (0.4, 360, 992),
)
GAIN = 0.005493331705679495
OFFSET = -0.005493331705679495
NODATA = 65535.0
UNDETECT = 0.0
QUANTITY = "PHIDP"
SOURCE_NODE = "NOD:fikor"


def extract_volume(raw, expected_sig=EXPECTED_SIG, source_node=SOURCE_NODE):
    """Return (payload bytes, list of per-sweep dicts). Raises H5Error on any
    deviation from the pinned task signature or PHIDP coding."""
    f = H5File(BytesSource(raw))
    root = f.group_links(f.root_header)
    what = f.attrs(root["what"])
    if source_node not in str(what.get("source", "")).split(","):
        raise H5Error(f"root what/source {what.get('source')!r} lacks {source_node}")
    if not str(what.get("version", "")).startswith("H5rad 2."):
        raise H5Error(f"unexpected ODIM version {what.get('version')!r}")
    names = sorted((k for k in root if k.startswith("dataset")), key=lambda k: int(k[7:]))
    if names != [f"dataset{i}" for i in range(1, len(expected_sig) + 1)]:
        raise H5Error(f"dataset groups {names} do not match the {len(expected_sig)}-sweep task")
    payload = bytearray()
    sweeps = []
    for i, (elangle, nrays, nbins) in enumerate(expected_sig, start=1):
        ds = f.group_links(root[f"dataset{i}"])
        where = f.attrs(ds["where"])
        got = (where.get("elangle"), where.get("nrays"), where.get("nbins"))
        if got != (elangle, nrays, nbins):
            raise H5Error(f"dataset{i}: where (elangle, nrays, nbins) {got} != pinned {(elangle, nrays, nbins)}")
        moments = []
        for k in ds:
            if k.startswith("data") and k[4:].isdigit():
                mw = f.attrs(f.group_links(ds[k])["what"])
                if mw.get("quantity") == QUANTITY:
                    moments.append((k, mw))
        if len(moments) != 1:
            raise H5Error(f"dataset{i}: {len(moments)} {QUANTITY} moments")
        k, mw = moments[0]
        coding = (mw.get("gain"), mw.get("offset"), mw.get("nodata"), mw.get("undetect"))
        if coding != (GAIN, OFFSET, NODATA, UNDETECT):
            raise H5Error(f"dataset{i}/{k}: PHIDP coding {coding} != pinned")
        shape, data = f.read_u16_2d(f"dataset{i}/{k}/data")
        if shape != (nrays, nbins):
            raise H5Error(f"dataset{i}/{k}: shape {shape} != {(nrays, nbins)}")
        payload += data
        sweeps.append({"dataset": f"dataset{i}", "moment": k, "elangle": elangle,
                       "nrays": nrays, "nbins": nbins})
    return bytes(payload), sweeps


def code_stats(payload: bytes) -> dict:
    vals = struct.unpack(f"<{len(payload) // 2}H", payload)
    n = len(vals)
    zeros = vals.count(0)
    nodata = vals.count(65535)
    return {
        "value_count": n,
        "undetect_count": zeros,
        "nodata_count": nodata,
        "undetect_share": zeros / n,
        "distinct_codes": len(set(vals)),
        "min": min(vals),
        "max": max(vals),
    }
