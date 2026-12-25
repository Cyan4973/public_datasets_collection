# DANDI:002055 intraoperative radial arterial blood pressure (cardiopulmonary bypass), float64

This recipe emits one intraoperative hemodynamic waveform from cardiac-surgery patients,
recorded before, during and after cardiopulmonary bypass (CPB):

- `abp_radial_artery_pressure_mmhg_f64`: radial-artery blood pressure in mmHg,
  `/acquisition/ABPTrace/data`.

The co-recorded transcranial-Doppler MCA velocity (`/acquisition/TCDtrace/data`, cm/s) is
checked structurally but **not emitted**. The Strict v2 breadth gate found it redundant (see
Novelty). The dataset id still contains `tcd_velocity` because it was fixed when the
candidate was created.

One sample is the whole stored ABP series of one published session-segment NWB file. The
series is sampled at 240 Hz, and most segments hold 72,001 rows (5 minutes). The values
are native little-endian float64 and are copied byte for byte.

- Source: DANDI:002055, "Ultralow frequency vaso-oscillations in human cerebral arteries
  occur independently from Mayer waves" (Duckworth, 2026). It is a **draft** dandiset with
  202 NWB assets (614,374,112 bytes) from 16 subjects.
- License: the draft version metadata says `"license": ["spdx:CC-BY-4.0"]` and access is
  `dandi:OpenAccess`. Every used asset record also reports `dandi:OpenAccess`.
  `download.sh` re-checks both on every run. The citation in `manifest.toml` is copied
  verbatim from the version's `citation` field.
- Sensitive data: these are de-identified human clinical physiological recordings. The
  manifest flags them as sensitive personal data, as the PhysioNet clinical recipes do.
  Only waveform values are emitted. Age and sex, which are present in the NWB and asset
  metadata, are never read.
- Realized output: 187 samples (one per kept file) from 15 patients, 13,478,586 values,
  107,828,688 bytes. The value policy excluded no sample.
- Download: 187 whole files, 569,206,592 bytes, plus about 0.6 MB of API JSON.

## Draft pinning

The dandiset has no published (immutable) version. It was created on 2026-11-12 and its
assets were last modified on 2026-12-14. The dandi_002181 recipe was accepted from a draft
on the same basis. Inputs are pinned per asset in `segments.tsv`: asset id, path, size,
dandi-etag, DANDI sha2-256, and the content-addressed S3 blob URL
(`dandiarchive.s3.amazonaws.com/blobs/...`). Files are fetched from those blob URLs, never
from presigned redirect URLs, and each file must match its sha2-256.

`check-metadata` runs at download and build time. It fails if any pinned kept asset has
changed or disappeared from the draft listing, so a later edit to the draft cannot change
the inputs silently. Changes to excluded assets and new unpinned assets only produce
warnings. The version's `assetsSummary` is stale (it reports 180 files and 15 subjects,
while the listing has 202 files and 16 subjects), so it is not pinned.

## Selection (pinned in `segments.tsv`)

All 202 assets are listed in (subject, offset, path) order. File names encode
`sub-<N>_ses-<PreCPB|OnCPB|PostCPB|NoCPB>-[ICM]<offset>`, where the offset is a sample
index at the file's own rate. No two assets share a sha2-256, so there are no byte-identical
duplicate assets. 15 assets are excluded before download:

| excluded | reason |
|---|---|
| all 14 sub-14 files (`sub-14_ses-NoCPB-{783000,936000,1026000,1116000,1206000,1296000,1494000,1584000,1674000,1854000,1944000,2079000,2169000,2259000}`) | Different acquisition regime. A probe of NoCPB-783000 found 90,001 rows at 300 Hz (timestamps i/300 s) and ABP on a 0.01 mmHg lattice with 3,077 distinct values (sorted-distinct gap mode 0.01). TCD is on the same 0.03 lattice, but at 300 Hz. |
| `sub-12_ses-PreCPB-914400` | Overlaps `sub-12_ses-PreCPB-885600`. Samples 914,400..986,400 cover 43,201 of the other file's 72,001 rows. A range probe found 8,000 ABP values at the overlap byte-identical. |

The remaining 187 files are kept:

- by session: OnCPB 121, PostCPB 33, PreCPB 27, NoCPB 6 (sub-13, no bypass but the same
  240 Hz / 0.2 / 0.03 regime);
- by subject: 1: 28, 2: 6, 3: 25, 4: 16, 5: 3, 6: 14, 7: 6, 8: 7, 9: 16, 10: 14, 11: 5,
  12: 8, 13: 6, 15: 6, 16: 27.

Most consecutive segments of a subject touch: segment k ends on the sample where segment
k+1 starts, so the boundary sample is in both files. The build requires kept segments of a
subject not to overlap by more than that one sample.

### sub-12 size variants (checked explicitly)

All 6 kept sub-12 files that are not 72,001 rows long were fetched whole during probing.
Each has 240 Hz timestamps, an ABP gap mode of 0.2 and a TCD gap mode of 0.03 (TCD is listed
for completeness only):

| file | rows | ABP distinct / range | TCD distinct / range |
|---|---|---|---|
| PreCPB-1 | 72,000 | 426 / -0.0092..127.6 | 565 / 9.49..61.65 |
| PreCPB-1029360 | 51,841 | 216 / 53.19..96.39 | 336 / 27.01..57.56 |
| OnCPB-1297200 | 95,041 | 165 / 40.19..72.99 | 331 / 23.16..48.74 |
| OnCPB-1438320 | 57,601 | 28 / 53.19..58.6 | 237 / 22.25..46.02 |
| OnCPB-1590960 | 77,761 | 132 / 52.99..79.2 | 362 / 22.25..52.8 |
| PostCPB-1749360 | 92,161 | 148 / 51.19..81.19 | 395 / 25.15..57.62 |

The first 16 ABP values of PreCPB-1 are the start-of-recording ramp from about 0 mmHg, and
they are off the 0.01 grid. That explains the sub-12 minimum of -0.0092. The values are
kept, and the index counts them as `artifact_values` and `off_grid_values`.

## Decode

The parser is pure standard-library Python. `scripts/cpb.py` imports the accepted strict
HDF5 subset reader `nwb_hdf5.py` from
`datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/`. It
imports the reader and does not copy it. Any of the following deviations is fatal:

- `/acquisition` must hold `ABPTrace` and `TCDtrace`, and at most also `TempTrace` (the
  nasal temperature in sub-1..6, which is never emitted);
- each group must be a core `TimeSeries` with members exactly `data` and `timestamps`;
- `data` must be (N,), contiguous, unfiltered H5T_IEEE_F64LE with size 8 x N, with unit
  `mmHg` / `cm/s`, `conversion` 1.0, `offset` 0.0 and `resolution` -1.0;
- `timestamps` must be (N,) f64 with unit `seconds`, and ABP and TCD must have the same N.

The TCDtrace checks above are kept even though TCD is not emitted: they confirm that each
file has the expected co-recorded layout. In the probed files ABP data starts at byte 152,720.

## Values

The probes were 6 whole 72,001-row files fetched by the scout and by this recipe, the 7
size-variant / sub-14 files, and the first 8,000 ABP and TCD values of all 182
standard-size files (range requests, 23 MB). They show:

- ABP sits on a ~0.19996 mmHg step written with two decimals. Values run 39.79, 39.99,
  40.19, 40.39, 40.6, ..., so the gaps between sorted distinct values are 0.20, with
  0.19/0.21 where the rounding crosses. The gap mode is 0.2 in all 182 heads. Values are
  sample-and-held, and 50-87% of consecutive values repeat. Each segment has 11-430
  distinct values in the probes; on-bypass segments are flat and low-cardinality.
- TCD sits on a ~0.03 cm/s step written with two decimals. The gap mode is 0.03 in all 182
  heads. About 14-30% of consecutive values repeat, and there are 120-600 distinct values
  per segment.
- Publisher gap fills: a few files contain short runs (3-25 samples) of values off the
  0.01 grid. These are linear interpolations between two lattice values, for example
  `75.79, 73.19, 72.7977, 72.4054, ...`. They are kept in place and counted per sample in
  `off_grid_values`.
- Artifacts: rare ABP excursions outside physiological range are kept in place and counted
  in `artifact_values`. They are arterial-line flush and zeroing events, for example
  sub-3_ses-OnCPB-3258960 with 452 of its first 8,000 values above 200 mmHg, up to 275,
  and a dip to -73. TCD dropouts toward 0 cm/s (lost insonation) are rare too, for example
  sub-3 PostCPB-3412800 with 578 of 8,000 head values at or below 1 cm/s. Whole-file
  shares are decided by the policy below.
- There are no NaN or Inf values. Timestamps are exactly i/240 s, with a maximum error of
  6e-14 s.
- float64 is the honest carrier: the values are decimals on a non-dyadic step, only about
  0.4-9% are float32-exact, and no integer-code form is published.

Value policy (ABP only): build excludes a sample (the reason is recorded in
`filtered/.../ingest_stats.json`) when any of the following holds, and verify reaches the
same decision independently:

- the description attribute is not `Radial artery blood pressure`;
- any timestamp differs from i/240 s by more than 1e-9 s;
- the sample has fewer than 10,000 values, any non-finite value, or fewer than 8 distinct
  values;
- **lattice rule**: among the distinct values that lie on the 0.01 grid, the mode of the
  gaps between consecutive sorted values is not 0.2 ± 0.0105.
  Off-grid interpolated values are left out of the gap computation, because a long fill
  run would otherwise add many tiny gaps and hide the lattice; the synthetic self-test
  covers this case;
- the top value holds more than 50% of the sample;
- more than 5% of values are off the 0.01 grid (interpolated fills);
- more than 5% of values fall outside [15, 250] mmHg, which indicates a flush- or
  zeroing-dominated segment;
- **flatline**: one value repeats more than 2,400 times in a row (10 s). The probed heads
  show at most 58;
- the whole-array, first-10,000-value or last-10,000-value SHA-256 equals that of an
  earlier kept sample.

Excluded samples are never trimmed or patched. At least 150 samples must survive. In the
realized build, all 187 pass.
Realized full-build statistics over the 187 ABP samples:

- 9 samples contain out-of-range values, at most 0.24% of a sample. The extremes are
  sub-4_ses-PostCPB-2988240 (−155.6..299.2 mmHg, 130 values) and sub-3_ses-OnCPB-3340800
  (−101..227.4).
- 13 samples contain off-grid interpolated values, at most 0.33% of a sample.
- The longest held run is 64 values and the top value holds at most 9.4% of a sample.
- Samples have 28-690 distinct values, 51-86% of consecutive values repeat, and at most
  9.7% of values are float32-exact. The index records `min`/`max` (from the stored float64), `gap_mode`,
`distinct_values`, `top_count`, `longest_run`, `off_grid_values`, `artifact_values`,
`float32_exact_values`, `repeated_consecutive_values`, subject, session kind, ICM flag,
offset, asset id and the SHA-256 of the sample.

`verify_cpb.py` uses separate code for each step: a whole-file SHA-256, its own path walk,
`struct.iter_unpack` decoding, an integer micro-unit gap mode over the centi-unit grid, its
own run, artifact and timestamp scans, and its own duplicate bookkeeping. It byte-compares
every sample with its source span and checks every index field, the exclusion set, the
sample directories and the manifest counts.

## Homogeneity

The material is one study and one monitoring chain. ABP is 240 Hz, with one unit and one
0.2 mmHg lattice in every kept file; sub-14, with a different rate and lattice, is excluded.
PreCPB, OnCPB, PostCPB and NoCPB segments stay in the same series: the
sensor, export and lattice are the same, and only the physiology differs (pulsatile versus
pump flow), which is the subject of the study. The sub-16 files carry an `ICM` tag in their
names, which presumably refers to the ICM+ export software. Their probed heads show the
same 240 Hz rate and the same 0.2 / 0.03 lattice, so they stay in. Timestamps (auxiliary at
best), TCD (zlsim-redundant), TempTrace (sub-1..6 only, about 8 distinct values) and
session labels are not emitted as series.

Caveat: the 187 segments come from only 15 patients, and segments of the same patient are
consecutive 5-minute slices of one surgery, so they are strongly correlated. Patients
contribute between 3 and 28 segments.

## Novelty

- `novelty.py` finds no 002055 recipe, registry entry, ledger entry or downstream family.
  The only other recipes on the same host are 20 different DANDI dandisets.
- ABP: the only ABP family is `physionet_mimic3wdb_abp_i8` (8-bit WFDB codes from ICU
  bedside monitors). There is no 64-bit arterial pressure material.
- Strict v2 (`zlsim.py gate`, run 2026-12-24 on the full build of both candidate series):
  - ABP: **not redundant**. Its own trained compressor gets 45.5x (`zl.tokenize_numeric_sorted`),
    the production geomean is 51.6x, and the gap is +13.3%. The nearest feature neighbour is
    `usgs_nwis_ph_daily:usgs_ph_f64` at fdist 0.194, above the 0.15 threshold. No
    neighbour meets the compression-equivalence test: the closest one with a measured
    ratio, `noaa_coops_air_pressure_f64`, has d_bf 0.455.
  - TCD: **redundant**, a clone of `usgs_nwis_dissolved_oxygen_daily:usgs_dissolved_oxygen_f64`
    (fdist 0.136, d_bf 0.036, c_top3 0.082, gap −0.02% vs −0.08%). Following the screener's
    rule (drop the redundant series and keep the other), TCD was removed from the emitted
    series. The existing `physionet_cves_hut_tcd_mca_velocity_i16` family (16-bit WFDB,
    500 Hz) already covers TCD material at another width.

## Files

- `segments.tsv`: all 202 assets with columns order, subject, session kind, ICM flag,
  offset, label, asset id, path, size, dandi-etag, sha2-256, S3 blob URL, status
  (keep/exclude) and reason.
- `download.sh` runs the self-test, `check-metadata`, fetches the 187 blobs with size and
  sha2-256 checks, then runs `inventory` (decode and value policy, writing
  `downloads/.../inventory.json`).
- `build.sh` runs the self-test, `check-metadata` from the cache, then `build`, which
  re-hashes every file and writes the samples, `index/.../samples.jsonl` and
  `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_cpb.py`.
- `scripts/cpb.py` holds the selection (`discover`, used once to write `segments.tsv` from
  the listing), the metadata checks, the decode, the policy and the build.
- `scripts/verify_cpb.py` is the independent verifier.
- `scripts/cpb_selftest.py` builds a 002055-like NWB/HDF5 file byte by byte, using writer
  helpers imported from the OpenScope recipe's `selftest.py`. Both decode paths must agree
  on the spans and on every ABP statistic, and the TCD companion must be located but not
  emitted:
  - 9 structural corruptions must be rejected;
  - 9 value-policy corruptions must be rejected: 300 Hz, short, NaN, 0.01 lattice,
    constant, flatline, artifact-dominated, fill-dominated, and a wrong description;
  - a short interpolated run, a 2% flush artifact and a TempTrace member must be accepted.
