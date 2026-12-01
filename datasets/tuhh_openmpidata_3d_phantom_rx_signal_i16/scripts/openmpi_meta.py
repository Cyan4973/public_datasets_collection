#!/usr/bin/env python3
"""Pinned source facts and MDF metadata checks for the OpenMPIData 3D phantom files.

Used by download.sh (payload validation), build.py and verify.py.  Every
structural fact is re-derived from each file's own HDF5 metadata and then
compared with the pinned expectation; nothing is read from a fixed offset
without first being confirmed by the parsed object headers.

CLI (used by download.sh):
  openmpi_meta.py data-end --phantom P --head PATH --tail PATH
      parse metadata from the downloaded header prefix + tail, check it, and
      print the exclusive end offset of the leading FRAMES_PER_FILE frames.
  openmpi_meta.py check --phantom P --head PATH --tail PATH
      full check of a completed head range (metadata + payload coverage).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from array import array

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from mdf_h5 import H5Error, MDFReader, SparseFile  # noqa: E402

DATASET_ID = "tuhh_openmpidata_3d_phantom_rx_signal_i16"
SERIES_ID = "openmpi_3d_phantom_rx_signal_i16"
BASE_URL = "https://media.tuhh.de/ibi/openMPIData/data/measurements"
FILE_SIZE = 646306777
FRAMES_TOTAL = 2000
FRAMES_PER_FILE = 300
CHANNELS = 3
SAMPLES = 53856
FRAME_VALUES = CHANNELS * SAMPLES
FRAME_BYTES = FRAME_VALUES * 2
DATA_SIZE = FRAMES_TOTAL * FRAME_BYTES
EXPECTED_DATA_ADDRESS = 28394  # re-derived per file; must match
META_HEAD_BYTES = EXPECTED_DATA_ADDRESS
TAIL_START = EXPECTED_DATA_ADDRESS + DATA_SIZE  # 646300394
TAIL_BYTES = FILE_SIZE - TAIL_START  # 6383
HEAD_BYTES = EXPECTED_DATA_ADDRESS + FRAMES_PER_FILE * FRAME_BYTES

# phantom -> pinned facts.  head_sha256 covers bytes [0, HEAD_BYTES) of each
# downloaded *.head300 range (pinned after the first download, 2026-11-30).
SOURCES = {
    "shapePhantom": {
        "url": f"{BASE_URL}/shapePhantom/3.mdf",
        "last_modified": "Wed, 09 Oct 2019 21:03:41 GMT",
        "experiment_name": "VolumePhantom3D (E13)",
        "experiment_number": 13,
        "meta_head_sha256": "169297bae35c9c333b3107329db2ed451c2fb001b6add8ec2b7abe0c54abdbe9",
        "tail_sha256": "d3513451fab01ba1c65a5bdfe90254dba8fa0e57be826304b75ca5656dc85fe2",
        "head_sha256": "17eda1c34c685051db7bb84bff28a534988fc370251bff09434545237c600cae",
    },
    "resolutionPhantom": {
        "url": f"{BASE_URL}/resolutionPhantom/3.mdf",
        "last_modified": "Wed, 09 Oct 2019 21:04:25 GMT",
        "experiment_name": "ResolutionPhantom3D (E2)",
        "experiment_number": 2,
        "meta_head_sha256": "ae76024ee3bd92d8fa21a4f5da57364effebd0aa0b0a61f0788676978fe7586f",
        "tail_sha256": "f9972c978ba084a0f53d89b5225f589a59c3a991fe5fbe4a31a97466940be4c7",
        "head_sha256": "5c51adfa89f07d201b9e3b5a2992c40bdee21f748d9fe259259312a8a3929b64",
    },
    "concentrationPhantom": {
        "url": f"{BASE_URL}/concentrationPhantom/3.mdf",
        "last_modified": "Wed, 09 Oct 2019 21:02:46 GMT",
        "experiment_name": "ConcentrationPhantom3D (E24)",
        "experiment_number": 24,
        "meta_head_sha256": "06c20fccba743b4b3068079388f08a0bdeffc4a04bd3a11e4fa8383c5647065a",
        "tail_sha256": "96bb626bc94674935c0dab8e3bfa0b3b966e1411831b6487c803436b8dddb6c4",
        "head_sha256": "01228474bb9309a355a9a33b58b404b8940d756e29322b1e1188b98e8248c8e8",
    },
}

MEASUREMENT_LINKS = {
    "data", "isBackgroundCorrected", "isBackgroundFrame", "isFastFrameAxis",
    "isFourierTransformed", "isFramePermutation", "isFrequencySelection",
    "isSpectralLeakageCorrected", "isTransferFunctionCorrected",
}


def head_name(phantom: str) -> str:
    return f"{phantom}_3.mdf.head{FRAMES_PER_FILE}"


def tail_name(phantom: str) -> str:
    return f"{phantom}_3.mdf.tail"


def open_reader(head: str, tail: str) -> tuple[SparseFile, MDFReader]:
    sparse = SparseFile([(0, head), (TAIL_START, tail)], FILE_SIZE)
    return sparse, MDFReader(sparse)


def _scalar(reader: MDFReader, path: str):
    ds, values = reader.read_values(path)
    if ds.element_count != 1:
        raise H5Error(f"{path}: expected scalar, shape {ds.shape}")
    return values[0]


def check_metadata(reader: MDFReader, phantom: str) -> dict:
    facts = SOURCES[phantom]
    problems: list[str] = []

    def expect(label: str, actual, wanted) -> None:
        if actual != wanted:
            problems.append(f"{label}: {actual!r} != {wanted!r}")

    root = reader.group_links(reader.root_address)
    expect("root links", sorted(root), sorted(["acquisition", "experiment", "measurement", "scanner", "study", "time", "tracer", "uuid", "version"]))
    expect("/version", reader.read_string("/version"), "2.0")
    expect("/scanner/manufacturer", reader.read_string("/scanner/manufacturer"), "Bruker/Philips")
    expect("/scanner/name", reader.read_string("/scanner/name"), "Preclinical MPI System")
    expect("/scanner/topology", reader.read_string("/scanner/topology"), "FFP")
    expect("/experiment/name", reader.read_string("/experiment/name"), facts["experiment_name"])
    expect("/experiment/number", _scalar(reader, "/experiment/number"), facts["experiment_number"])
    expect("/experiment/isSimulation", _scalar(reader, "/experiment/isSimulation"), 0)
    expect("/acquisition/numFrames", _scalar(reader, "/acquisition/numFrames"), FRAMES_TOTAL)
    expect("/acquisition/numPeriods", _scalar(reader, "/acquisition/numPeriods"), 1)
    expect("/acquisition/numAverages", _scalar(reader, "/acquisition/numAverages"), 1)
    expect("/acquisition/drivefield/numChannels", _scalar(reader, "/acquisition/drivefield/numChannels"), 3)
    expect("/acquisition/drivefield/baseFrequency", _scalar(reader, "/acquisition/drivefield/baseFrequency"), 2500000.0)
    expect("/acquisition/drivefield/divider", list(reader.read_values("/acquisition/drivefield/divider")[1]), [102, 96, 99])
    expect("/acquisition/receiver/numChannels", _scalar(reader, "/acquisition/receiver/numChannels"), CHANNELS)
    expect("/acquisition/receiver/numSamplingPoints", _scalar(reader, "/acquisition/receiver/numSamplingPoints"), SAMPLES)
    expect("/acquisition/receiver/bandwidth", _scalar(reader, "/acquisition/receiver/bandwidth"), 1250000.0)
    expect("/acquisition/receiver/unit", reader.read_string("/acquisition/receiver/unit"), "a.u.")
    dcf_ds, dcf = reader.read_values("/acquisition/receiver/dataConversionFactor")
    expect("dataConversionFactor shape", dcf_ds.shape, (CHANNELS, 2))
    expect("dataConversionFactor", list(dcf), [1.0, 0.0] * CHANNELS)

    meas = reader.group_links(reader.resolve("/measurement"))
    expect("/measurement links", set(meas), MEASUREMENT_LINKS)
    for flag in ("isFourierTransformed", "isSpectralLeakageCorrected", "isTransferFunctionCorrected",
                 "isFrequencySelection", "isBackgroundCorrected", "isFramePermutation", "isFastFrameAxis"):
        expect(f"/measurement/{flag}", _scalar(reader, f"/measurement/{flag}"), 0)

    ds = reader.dataset("/measurement/data")
    expect("data shape", ds.shape, (FRAMES_TOTAL, 1, CHANNELS, SAMPLES))
    if ds.dtype is None:
        problems.append("data datatype unparsed")
    else:
        expect("data datatype", (ds.dtype.type_class, ds.dtype.size, ds.dtype.signed, ds.dtype.little_endian, ds.dtype.bit_offset, ds.dtype.precision),
               (0, 2, True, True, 0, 16))
    expect("data filters", ds.has_filters, False)
    expect("data layout class", ds.layout_class, 1)
    expect("data size", ds.data_size, DATA_SIZE)
    expect("data address", ds.data_address, EXPECTED_DATA_ADDRESS)

    bg_ds, bg = reader.read_values("/measurement/isBackgroundFrame")
    expect("isBackgroundFrame shape", bg_ds.shape, (FRAMES_TOTAL,))
    background = [i for i, v in enumerate(bg) if v]
    if set(bg) - {0, 1}:
        problems.append("isBackgroundFrame has values outside {0,1}")
    if any(bg[i] for i in range(FRAMES_PER_FILE)):
        problems.append("leading kept frames include background frames")
    if problems:
        raise H5Error(f"{phantom}: metadata check failed: " + "; ".join(problems))
    return {
        "phantom": phantom,
        "data_address": ds.data_address,
        "data_size": ds.data_size,
        "shape": list(ds.shape),
        "kept_frames": FRAMES_PER_FILE,
        "kept_end_offset": ds.data_address + FRAMES_PER_FILE * FRAME_BYTES,
        "data_conversion_factor": list(dcf),
        "background_frame_count": len(background),
        "background_first": background[0] if background else None,
        "background_last": background[-1] if background else None,
        "experiment_name": facts["experiment_name"],
        "start_time": reader.read_string("/acquisition/startTime"),
        "tracer_concentration_mol_per_l": list(reader.read_values("/tracer/concentration")[1]),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["data-end", "check"])
    parser.add_argument("--phantom", required=True, choices=sorted(SOURCES))
    parser.add_argument("--head", required=True)
    parser.add_argument("--tail", required=True)
    args = parser.parse_args()
    sparse, reader = open_reader(args.head, args.tail)
    try:
        info = check_metadata(reader, args.phantom)
        if args.command == "data-end":
            print(info["kept_end_offset"])
            return 0
        head_size = os.path.getsize(args.head)
        if head_size != info["kept_end_offset"] or head_size != HEAD_BYTES:
            raise H5Error(f"head range is {head_size} bytes, expected {info['kept_end_offset']}")
        # payload sanity: every kept frame must be non-constant per channel
        with open(args.head, "rb") as handle:
            for frame in range(FRAMES_PER_FILE):
                handle.seek(info["data_address"] + frame * FRAME_BYTES)
                raw = handle.read(FRAME_BYTES)
                values = array("h")
                values.frombytes(raw)
                for ch in range(CHANNELS):
                    part = values[ch * SAMPLES : (ch + 1) * SAMPLES]
                    if min(part) == max(part):
                        raise H5Error(f"{args.phantom}: frame {frame} channel {ch} is constant")
        print(json.dumps({"payload_validation": "ok", **info}, sort_keys=True))
        return 0
    finally:
        sparse.close()


if __name__ == "__main__":
    raise SystemExit(main())
