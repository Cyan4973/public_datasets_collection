# OOI RCA 2021 Community DAS: OptaSense QuantX North-Cable Optical Phase (int32)

In November 2021 the Ocean Observatories Initiative (OOI) Regional Cabled Array (RCA) ran a
community test of distributed acoustic sensing (DAS) on its two submarine power/telecom cables
offshore Pacific City, Oregon. This recipe collects the **native int32 optical phase**
recorded by the OptaSense QuantX interrogator on the **North cable, transmit fiber**, in the
long-range configuration `North-C1-LR-P1kHz-GL50m-Sp2m-FS200Hz` (1 kHz pulse rate, 51.05 m
gauge length, 2.04 m channel spacing, 200 Hz output, 32,600 loci, 60-s HDF5 files,
2,399 files from 2021-11-03T22:08Z to 2021-11-05T14:06Z).

- Source: <http://piweb.ooirsn.uw.edu/das/> (readme:
  <http://piweb.ooirsn.uw.edu/das/processed/metadata/readme.pdf>)
- License: OOI Data Use Policy 1102-00010 with User Terms 1102-00020 (free public use including
  copying, redistribution and derivative works, with NSF/OOI attribution). The policy explicitly
  covers project-specific instruments attached to OOI infrastructure. The OOI news release of
  February 2022 states the U.S. Navy reviewed the data and "released the data for public use".
  Both are fetched and checked by `download.sh`.
- The OptaSense acquisition report (`processed/metadata/Optasense/Summary-UW-OOI-QuantX-DataAcquisition-October2021 - Issue 2.pdf`)
  documents the configuration (Length 65.2 km at 2 m channel spacing, 32,600 channels,
  200 Hz, 50 m gauge) but carries a vendor "Proprietary" marking. It is cited only, never
  downloaded.

## What one sample is

One sample is the complete 60-s trace of one fibre locus: `/Acquisition/Raw[0]/RawData[locus, :]`,
12,000 little-endian int32 values (48,000 bytes) in units of 2π/65536 rad
(`RawDataUnit = 'rad * 2PI/2^16'`, `RawDescription = 'Diversity Processed Phase Dual Pulse
Balanced. Ocp 20'`). The dataset's `Dimensions` attribute is `['locus', 'time']`. Values are
smooth along time and jump between loci, which confirms the axis order. Values are stored
unchanged: no unwrapping, de-meaning or rescaling. The interrogator already outputs continuous
("unwrapped") phase: one 2π cycle is 65,536 counts, and traces span 1e6-1.7e7 counts within 60 s
(many cycles) with no 2π jumps. Hence "unwrapped_phase" in the id; the recipe adds no
unwrapping of its own.

Realized build (2026-12-23): 4,925 traces, none dropped. Each trace has 11,620-12,000 distinct
values (median 11,954). A spot check of 8 traces gave per-step std 1.3e3-9e3 counts against
value std 1.9e5-4.2e6. The only native int32 wrap-arounds are 10 steps in one surf-zone trace
(file 2021-11-05T020702Z, locus 1550); they are kept as recorded and counted in the index.

## Selection

- **Files:** five files at the centres of five equal bins of the sorted run listing (indices
  239, 719, 1199, 1679, 2159 of 2,399), i.e. 2021-11-04 02:07, 10:07, 18:07 and 2021-11-05
  02:07, 10:07 UTC, one minute every 8 h. They total 4.11 GB. The server ignores HTTP Range,
  so whole files are needed, and five fit the 5 GB download cap.
- **Loci:** 942..32459 is the channel range of the published channel-location table
  `north_DAS_latlondepth.txt` (E. Williams, Caltech): beach landing at 1,884 m to the
  repeater / offshore limit of interrogation at 64,918 m. Inside it, every 32nd locus is kept
  (942, 974, ..., 32430; 985 loci). The 65.3 m spacing exceeds the 51 m gauge, so kept
  channels share no fibre. The onshore fibre (loci 0..941) and the loci past the repeater are
  never read.
- **Degenerate rule:** a trace with fewer than 16 distinct values is dropped and recorded.
  None is expected. `verify.sh` re-applies the rule.

Expected output: 5 × 985 = 4,925 samples, 236,400,000 bytes.

## Character of the data

Each locus carries a large static offset plus slow drift, ocean-wave and microseism loading,
whale calls and ship noise. The surf-zone loci near the beach (about 1,500-2,300) have step
standard deviations of 10^4-4·10^4 counts and offsets near ±2^31. Offshore loci have step
standard deviations of a few hundred to a few thousand counts. If a drifting locus crosses
±2^31, the native int32 wrap-around is kept as recorded; the index counts such steps
(`int32_wrap_steps`). In probes, 93-95% of values lie outside the int16 range.

## Decode

The decoder (`scripts/optasense_h5.py`) is pure stdlib. It resolves the superblock-v0
symbol-table groups `/Acquisition/Raw[0]` and reads version-1 object headers, including the
continuation block holding the datatype (signed int32 LE). It walks the version-1 chunk
B-tree from the layout message (6,016 chunks of 510 loci × 128 samples) and checks that the
grid is complete. Each chunk is decoded with zlib inflate, then the inverse byte shuffle
(element size 4), then `<i4`. Selected loci are assembled across the 94 time chunks, and the
last chunk is trimmed to 96 samples. `RawDataTime` (int64 µs) is decoded only for validation:
it must be strictly increasing, span 12,000 × 5 ms, and start within 2 min of the file-name
time.

## Scripts

- `download.sh`: small provenance files first (sha256-pinned readme, geometry table and
  policy PDF; content-checked news release), then the run listing, whose index positions
  are checked. Each HDF5 file is fetched whole into `.part` (no resume), checked against its
  pinned size and the HDF5 signature, and re-fetched whole on failure. Ends with
  `scripts/validate_download.py` (attribute pins, RawData shape/type/chunks/filters, complete
  chunk grid, time axis). SHA-256 digests are pinned (from the first download, 2026-12-23) and
  rejected on mismatch; `checksums.sha256` records them locally.
- `build.sh`: synthetic HDF5 self-test (`scripts/selftest.py`), then `scripts/build.py`. It
  writes `samples/<id>/das_optical_phase_i32/<UTC stamp>_locus<NNNNN>.i32le.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify.py` re-derives every trace with its own minimal HDF5 walk
  (its own chunk-tree walk and per-row byte-plane gather). It compares bytes, sha256, min/max
  and distinct counts, and checks drop records, stray files, duplicate traces, floors, the
  1 GB cap and the manifest scope.

All scripts honour `DATA_DIR` (default `.data`) and log to `$DATA_DIR/logs/<id>/`.

## Not used

ReceiveFiber, the C2/C3 high-frequency configurations, ShortDuration tests, the South cable,
the Silixa iDAS data, and the 2024/2025 `das24`/`das25` UW FiberLab experiment
(CC BY-NC-SA) are all excluded. The South cable and the HF configurations are different
regimes (different gauge, rate or fibre).
