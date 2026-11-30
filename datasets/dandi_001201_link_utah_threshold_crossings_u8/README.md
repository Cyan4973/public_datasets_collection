# LINK (DANDI:001201) Utah-array threshold-crossing counts, uint8

One sample = one recording session: the complete
`/analysis/ThresholdCrossings/data` matrix (T bins x 96 channels, T = 20,848 to
28,661) of the Chestek Lab LINK dataset. Each value is the number of multiunit
threshold crossings (-4.5 x RMS) on one Utah-array channel in macaque M1 within
one 20 ms bin. The values are stored as integer-valued float64 and narrowed
losslessly to uint8, keeping the stored row-major order (96 consecutive bytes
per time bin).

- Source: DANDI Archive dandiset 001201, published version `0.261026.1912`
  (DOI 10.48324/dandi.001201/0.261026.1912), 312 session NWB files, 12.56 GB.
- License: CC-BY-4.0. The version metadata says
  `"license": ["spdx:CC-BY-4.0"]` and access is `dandi:OpenAccess`.
  `download.sh` re-checks both on every run. The citation in `manifest.toml`
  is copied verbatim from the version's `citation` field.
- Output: 60 samples, 139,442,112 values = 139,442,112 bytes.
- Download: about 1.15 GB, all as HTTP byte ranges of the S3 blobs. That is
  ~24.5 MB of HDF5 metadata blocks, 1,115,536,896 bytes of ThresholdCrossings
  data and 11,620,176 bytes of timestamps. Whole files are never fetched, and
  neither SpikingBandPower nor kinematics is ever fetched.

## Selection (no picking)

The 312 assets are sorted by path. That is session date order; on the 9 days
with two sessions, the second sort key is the `obj-` id. The recipe keeps ranks
`floor(312 * (2j + 1) / 120)` for j = 0..59, the centres of 60 equal strata:
ranks 2, 7, 13, ..., 309. The kept sessions run from 2020-02-04 to 2023-06-20
and cover the whole 3.5-year span evenly. The rule does not look at activity,
quality or task style; the result has 33 center-out (CO) and 27 random-target
(RD) sessions. `check-metadata` recomputes the rule over the live listing and
requires it to equal `sessions.tsv`. `verify_tc.py` recomputes it a second
time with its own code.

`sessions.tsv` pins, per session: rank, asset id, path, label, date, target
style, blob id, file size, DANDI etag, sha2-256, T, the byte addresses of the
data and timestamps datasets, and the number of recording pauses. The pins come
from a metadata probe of all 60 files on 2026-11-30, which fetched about 6-7
64 KiB blocks per file plus the timestamps.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, copied unchanged from
`dandi_000021_allen_npx_unit_spike_times_f64`, which got it from the IBL and
001076 recipes. `scripts/link_tc.py` walks
`/ -> analysis -> ThresholdCrossings` over cached 64 KiB blocks (`BlockStore`).
When the parser hits a block that is not cached yet, `download.sh` fetches it
with curl and runs the parser again. The walk requires:

- group `neurodata_type == "ElectricalSeries"` and description exactly
  `Threshold crossings (threshold = -4.5RMS) across time, in 20ms bins`.
  All 60 probed files match, so the threshold and bin rule are the same in
  every file;
- `data` of shape (T, 96), contiguous (layout class 1), no filter pipeline,
  H5T_IEEE_F64LE, size 8 x 96 x T, `conversion` 1.0 and `offset` 0.0;
- `timestamps` of shape (T,), contiguous, unfiltered, f64, unit `seconds`.

When a file is chunked, filtered or differs in any other way, the walk stops
with an error instead of guessing; none of the 60 does. The data attribute
`unit = "volts"` is the generic ElectricalSeries default of the NWB writer.
The values are counts.

Each float64 bit pattern is mapped through a 256-entry table
`bits(0.0)..bits(255.0) -> 0..255`. Any other pattern stops download
(`inventory`), build and verify alike: fractions, negatives, -0.0, values
above 255, NaN and Inf. `verify_tc.py` narrows again with a different method:
`int()` per value, an exact float round-trip comparison and an explicit
-0.0 count. It then byte-compares every sample file.

Timestamps are fetched only for validation. Every step must be at least
18.5 ms. Steps of 19-21 ms are one 20 ms bin; the timestamps are rounded to
the millisecond. Larger steps are recording pauses between bins. Sessions of
ranks 13, 267, 273, 283 and 304 have 1, 8, 13, 3 and 1 pauses, of 2-473 s.
These counts are pinned. The rows on either side of a pause are still
consecutive 20 ms bins, and the sample keeps all rows in stored order. The
index records each sample's pause count and first and last bin time.

## Homogeneity

All samples share one subject (Monkey N), the same implanted arrays and 96
channels, the same -4.5 RMS threshold, the same 20 ms bin, the same NWB writer
and one integer count lattice. Sessions differ in target presentation style:
CO and RD are two styles of the same finger task. They also differ in recording
date, and channel activity drifts over the years as the arrays age, which is
the reason the dataset was published. SpikingBandPower (a float power, a
different quantity) and the kinematics are excluded.

## Zero-dominated values: genuine measurements

About 90% of the values are 0. The fully probed 2020-02-04 session has a mode
share of 0.903; 4,800-value slices of two 2022 sessions gave 0.93-0.94. These
zeros are not fill or no-data. Each one is a measured "no threshold crossing
on this channel in this 20 ms bin": multiunit rates of a few to some tens of
Hz leave most 20 ms bins empty. This is exactly the input that intracortical
BCI decoders consume. Channels with no crossing in a whole session are kept,
and the index counts them (`silent_channels`). The index also records
`zero_fraction`, `mode_share`, `max` and `distinct_values` per sample.

## Realized output (build of 2026-11-30)

60 samples, 139,442,112 bytes, aggregate SHA-256
`d783e6631baea6532b59d8efa65930a310b861b9179c3ddf438de80ba238bedf`. Values
span 0..14. Overall zero share is 0.9372; per-session zero shares range from
about 0.90 to 0.97. Histogram: 0 = 130,689,483; 1 = 7,046,342;
2 = 1,283,207; 3 = 258,925; 4 = 57,352; 5..14 = 106,803 combined.

The values 10 and 11 are more frequent than 7..9. The cause is a single
noisy electrode in each of three sessions: channel 94 in ses-20220418 and
ses-20230608, and channel 25 in ses-20220926. Each crosses 10 or more times in
almost every 20 ms bin, which matches a noise or reference-pickup channel
rather than a neuron. There are no bins where 20 or more channels cross 10 or
more times at once, so there are no array-wide artifact bursts. These channels
are source content and are kept as stored. As with the silent channels,
nothing is masked.

## Novelty (honest ranking)

The kind of novelty is a new quantity in a known modality (extracellular
electrophysiology). The corpus already has DANDI recipes for patch-seq
current clamp f32, Allen Neuropixels spike times f64, zebrafish calcium f32
and IBL spike amplitudes f64. None of them holds binned multiunit counts or
intracortical-BCI features at any width. The scout's zlsim probe on one
session placed the nearest family (CMS `Electron_lostHits`, u8) at feature
distance 0.036, which is within the 0.05 "close" threshold. On compression,
training on that family's compressor cost 3.5% against the candidate's own
compressor, just past the 3% redundancy threshold. The gate result is
therefore expected to be borderline (OK, not STRONG) and is decided by
`zlsim.py gate` after the build.

## Files

- `download.sh` runs the self-test, then the license/listing/asset checks,
  then the metadata rounds, then the data and timestamps spans, then
  `inventory` (value domain, pause pins, span SHA-256s).
- `build.sh` runs the self-test, `check-metadata` and `meta-plan` from cache,
  then `build`, which writes samples, `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_tc.py`, which does an
  independent selection, HDF5 walk and narrowing, recomputes the stats, and
  checks the file set and the manifest counts.
- `scripts/selftest.py` builds a synthetic LINK-like HDF5 file byte by byte.
  The decode path must reproduce it exactly, and 15 corrupted variants must be
  rejected.
