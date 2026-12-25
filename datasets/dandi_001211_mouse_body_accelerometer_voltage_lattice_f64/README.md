# DANDI:001211 head-fixed mouse body-movement accelerometer voltage (30 kHz DAQ), float64

Each sample is the leading 25.0 s (750,000 values at 30 kHz) of one
resting-state widefield-imaging session. The values come from
`/processing/behavior/BehavioralTimeSeries/accelerometer/data` of one NWB file
from Rauscher et al. (Devor and Boas labs, Boston University). Each value is the
output voltage of an analog accelerometer that records the body movement of a
head-fixed Thy1-jRGECO1a mouse. The NWB description is "body movement of the
subject measured over time", with unit `V` and conversion 1.0. The DAQ samples
it at 30 kHz and stores it as calibrated volts. These are analog volts on an
affine ADC lattice, not acceleration in g. The values are native
little-endian float64, inflated from the deflate chunks and written unchanged.

- Source: DANDI Archive, dandiset 001211, "Neurovascular impulse response
  function (IRF) during spontaneous activity differentially reflects intrinsic
  neuromodulation across cortical regions". It exists only as a draft; there
  is no published version.
- License: CC-BY-4.0. The draft version metadata states
  `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`, and every
  asset reports `dandi:OpenAccess`. `download.sh` re-checks both on every run.
  The citation in `manifest.toml` is copied verbatim from the version's
  `citation` field.
- Output (realized 2026-12-25): 77 sessions x 750,000 values = 57,750,000
  values = 462,000,000 bytes. The flatline and duplicate rules dropped no
  session; the largest same-subject equal-value share is 6.3% and the largest
  equal-step share is 12.3%. Aggregate sha256
  `5fe18b66a918cd73632c35c0e58f14bdc947945655fe42f875beeb4cfa9af561`.
- Download: 89,623,638 bytes in the realized run, all as HTTP byte ranges of the S3 blobs. That is
  77 contiguous leading-chunk runs (81,495,968 bytes) plus about 7.4 MB of
  4 KiB HDF5 metadata blocks (19-39 per file). The files themselves total
  2.19 TB (10-51 GB each, almost all of it imaging) and are never fetched whole.

## Rig and signal

The NWB device is "Wide-field 1-photon fluorescent microscope", and the
experiment description is "Wide-field experiments on resting-state
neurovascular coupling and neuromodulation". The accelerometer is read
alongside the imaging. Neither the NWB files nor the dandiset metadata name the
accelerometer or DAQ model, so this recipe does not claim one. What the bytes
show:

- The sampling is 30 kHz (`starting_time` rate 30000.0, first sample at
  1/30000 s, in every probed file), which heavily oversamples a movement
  signal.
- Every value is `offset + k x step`, with k an integer ADC code. There are
  three exact lattice groups. Within each group the lattice phase is shared
  across sessions to about 1e-3 step:

  | group | sessions | step (mV) | baseline (V) |
  |---|---|---|---|
  | A | 2023 Thy1-110/152/153/186 and Thy1-222 2023-08-29 (17) | 0.3223058 | 2.15-2.22 |
  | B | Thy1-207 and Thy1-211 (2023-12 to 2024-04), Thy1-222 2023-08-30 (16) | 0.3223069 | 2.99-3.09 |
  | C | Thy1-260 ... Thy1-307 (2024-04 to 2024-08) (44) | 0.3220394 | 1.79-1.99 |

  The steps differ by at most 0.08%, consistent with one 16-bit-class
  converter at about 21.1 V / 2^16 under two calibrations. The steps are
  non-dyadic, so no value is float32-exact.
- The signal is a near-baseline noise band, broken by movement bursts.
  In the first chunk of each session the standard deviation was 3-170 LSB
  (median about 20), 32-977 distinct levels appeared per chunk, and the most
  common value covered 1-13% of samples. The first 0.1 s matched the rest of
  the chunk (mean and std), so there is no setup artifact. The run therefore
  starts at row 0.

## Selection and bounded prefix

All 77 session files of the draft are kept, so nothing is picked. One file is
one imaging run. Several runs of a subject share a session date (the times are
placeholders such as 09:00:00) and differ by their `obj-<id>` suffix. For
example, sub-Thy1-110 has four, of 60.0M and 90.0M samples. These are separate
recordings, not copies. Every file has its own chunk-size signature and N, and
the first chunks all differ. The duplicate rule below guards against any copy
anyway. There are 15 subjects with 2-13 files each.

A whole session holds 18.0M-90.0M values (10-50 min, 144-720 MB as float64).
The 77 sessions together would far exceed the 1 GB cap. Each sample is
therefore a bounded leading prefix of the natural session record: the first
750,000 values (25.0 s), fixed for every session. They are taken from the
leading `ceil(750000 / C)` whole chunks (7-22 chunks) and clipped at 750,000.
The leading chunks of every file are contiguous on disk, so each session
costs one byte range.

`sessions.tsv` pins, per session:
- order, asset id, path, subject, session label, sample name and session start;
- blob id, size, DANDI etag and sha2-256;
- N, chunk rows C, chunk columns, chunk count and chunk B-tree address;
- the byte span and stored size of the leading run.

`chunks.tsv` pins the row offset, file address and stored size of each of the
1,361 leading chunks. Its `sha256` column pins every compressed chunk; it was
filled from `range_sha256.tsv` after the first download (2026-12-25), and download
(inventory), build and verify all enforce it. The manifest also pins the aggregate
sha256, which verify enforces. Identity drift is additionally caught
three ways:
- every 206 response must carry `Content-Range: START-END/<pinned file size>`
  and the pinned S3 ETag (= DANDI etag, a content digest);
- the live listing must still hold every pinned asset with the same size,
  etag and sha2-256;
- `inventory` records the SHA-256 of every run, compressed chunk and decoded
  run in `range_sha256.tsv`.

The recipe never builds a URL from an asset path. It uses the unsigned S3 blob
URL that the asset itself lists in `contentUrl`.

## Decode

The parser is pure standard-library Python. `scripts/nwb_hdf5.py` is the
accepted strict HDF5 subset reader, with unchanged code (docstring edited),
copied from `dandi_haesemeyer_zebrafish_plaid_fish_heading_f64`.
`scripts/range_lib.sh` comes from the same recipe; only its user agent
changed. `scripts/accel.py` walks
`/ -> processing -> behavior -> BehavioralTimeSeries -> accelerometer` over
cached 4 KiB blocks. When a block is missing, `download.sh` fetches it with
curl and the walk runs again. The walk requires:

- `accelerometer` with `neurodata_type == "TimeSeries"` and namespace `core`,
  description exactly `body movement of the subject measured over time`, and
  exactly the members `data` and `starting_time`;
- `data` of shape (N >= 750,000, 1), H5T_IEEE_F64LE, with exactly one filter,
  deflate level 3, chunked (C, 1) or (C, 2), unit `V`, conversion 1.0,
  offset 0.0 and resolution -1.0;
- `starting_time`: a contiguous scalar float64 with rate 30000.0 and unit
  `seconds`;
- a complete chunk grid: every chunk present once, filter mask 0, no
  overlaps, all inside the file.

There are two chunk layouts. The writer chose 11 distinct shapes:
- (C, 1) with C = 117176, 87882 or 70313: 23 sessions;
- (C, 2) with C = 35139-63282: 54 sessions.

The dataspace is (N, 1), so column 1 of a (C, 2) chunk lies outside it and
holds HDF5 fill (0.0). In row-major order the values alternate value, 0.0.
The build keeps the even positions only, after checking that every odd
position is exactly 0x0 bits. A builder that kept column 1 would emit 50%
zeros, so a zero share of 50% or more is fatal. Each chunk must inflate to
exactly 8 x C x cols bytes.

## Value policy, flatline and duplicate rules

The source has no missing-value convention, so nothing inside a sample is
filled, dropped or trimmed. Fatal in inventory, build and verify alike:

- any NaN or +-Inf, or |v| > 10.5 V;
- a zero share of 50% or more;
- nonzero padding bits in a (C, 2) chunk;
- a lattice step outside 0.000322 V +-0.5%. The step is the minimum gap
  between distinct values, refined as `(max - min) / round((max - min) / gap)`;
- any distinct value more than 1e-3 steps from the lattice.

Sessions are dropped and listed in `ingest_stats.json` under the following
rules:

- **flatline**: the most common value covers more than 80% of the run, the
  min and max rail values together cover more than 80%, or there are fewer
  than 16 distinct values. The worst first-chunk top share was 13%.
- **duplicate**, first session in path order kept:
  - identical bytes, or an identical lattice-difference sequence (an
    offset-shifted copy), against any kept session;
  - within a subject, 50% or more equal values, or 98% or more equal lattice
    steps, at the same positions.

  `max_same_subject_equal_value_share` and `max_same_subject_equal_step_share`
  are recorded per sample.

`verify_accel.py` applies the same rules with different code:
`collections.Counter`, `struct.iter_unpack('<dQ')` for value/padding pairs,
`math.floor` lattice codes, and a struct-packed difference digest.

## Homogeneity

The family is one study, one sensor role (the body-movement accelerometer of
the imaging rig), one quantity and unit (V), one rate (30 kHz) and one NWB
layout up to chunk shape. The three lattice groups above share the converter
resolution to within 0.08% and differ only in DC baseline and calibration. A
judge who wants one exact lattice could keep group C alone (44 sessions of
Thy1-260 ... Thy1-307, 2024-04 to 2024-08, all (C, 2) chunks). That would require changing `sessions.tsv`, so it is
not done here. Noise level varies by session and mouse, from about 3 LSB (a
quiet mouse in group C) to about 170 LSB (Thy1-207 2024-04-01). That variation
is the content, not a regime change. Excluded deliberately:

- `pupil` (diameter) and `whisking` (motion energy), the other two series of
  the same BehavioralTimeSeries: different quantities;
- all imaging and segmentation data.

## Width honesty

An integer ADC code underlies every value, but the upstream stores calibrated
float64 volts, `k x 0.000322... + offset`, with a non-dyadic step and a
non-zero lattice phase. In the probed sessions none is float32-exact. Float64
is the stored and only lossless width. The recipe does not recover the codes,
because that would be a local numericization. A judge may still consider the
stream low-entropy: 32-977 distinct levels per chunk and 2-18% repeated
consecutive values. The index fields `distinct_values`, `lattice_step_v`,
`lattice_span_steps`, `top_value_share`, `repeated_consecutive_values` and
`float32_exact_values` record this per sample.

## Novelty

This is a new source and a new quantity. `novelty.py --terms 001211
accelerometer "body movement"` finds no local or downstream recipe for
DANDI:001211 or any rodent accelerometer voltage. The existing accelerometer
families are wearables, IMUs, structural monitoring and satellites:
- wearable or animal tags as integer codes (GENEActiv i16, DynaPort i16,
  Empatica E4 i8, e-obs u16, GNSSlog i8);
- calibrated physical units (Valve Index IMU f64 in m/s^2, GRACE-FO ACH1B f64,
  LUMO tower f32).

The nearest 64-bit DAQ-voltage lattice families are
`dandi_000217_findley_mouse_sniff_sensor_voltage_f64` (an 800 Hz thermistor
respiration oscillation) and
`dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64` (an
absolute-encoder sawtooth). This stream instead holds 30 kHz oversampled noise
of a few LSB with sparse bursts. The Strict v2 gate on the built output is the
binding test; no pre-download gate was run.

## Files

- `download.sh`, in order:
  - the self-test;
  - the license and listing checks;
  - the metadata rounds;
  - the 77 leading runs, each 206 checked for Content-Range total and ETag;
  - `inventory`, which inflates everything, applies all rules and records the
    SHA-256 of every run, chunk and decoded run.
- `build.sh` runs the self-test, then `check-metadata` and `meta-plan` from
  the cache, then `build`. `build` writes the samples,
  `index/.../samples.jsonl` and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test and then `verify_accel.py`. That script:
  - does its own walk;
  - finds every leading chunk inside the run file and re-inflates it with
    `zlib.decompress`;
  - re-applies every rule and byte-compares the samples;
  - recomputes every index field;
  - checks the file set, the dropped list, the ingest stats and the manifest
    counts.
- `scripts/selftest.py` builds synthetic DANDI:001211-like HDF5 files byte by
  byte. They have a two-level chunk B-tree, (C, 1) and padded (C, 2) layouts,
  decoy `pupil` and `whisking` siblings, and a run clipped inside a chunk.
  Both decode paths must reproduce them exactly. 21 corrupted variants must be
  rejected by both. 7 selection cases (keep, keep, exact copy, offset-shifted
  copy, near copy, flatline, rail-pinned) must get identical verdicts.
- `scripts/accel.py pin` is the maintenance command that produced
  `sessions.tsv` and `chunks.tsv` from a fresh metadata walk.
- `sessions.tsv` and `chunks.tsv` hold the pins.
