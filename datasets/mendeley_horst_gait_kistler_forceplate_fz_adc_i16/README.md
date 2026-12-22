# Horst overground walking: Kistler force-plate Fz channels as 16-bit ADC codes

One primary series, `gait_trial_forceplate_fz_adc_i16`. It holds the vertical
piezo channels (Fz1–Fz4 of each of two Kistler 9287CA type-3 plates, 8
channels in all), recorded at 1 kHz by a Qualisys Track Manager 2.7 16-bit
±10 V analog board. Each value is recovered as the exact signed 16-bit ADC
code. There is one sample per gait trial, channel-major
(`8 x analog_samples`), little-endian int16.

## Source and licence

- Mendeley Data `svx74xcrjr` version 3, DOI `10.17632/svx74xcrjr.3`:
  *A public dataset of overground walking kinetics and full-body kinematics
  in healthy adult individuals* (Horst, Lapuschkin, Samek, Müller,
  Schöllhorn, 2019). 57 healthy adults, about 20 barefoot overground gait
  trials each, Qualisys QTM 2.7.808, two Kistler 9287CA plates at 1000 Hz.
- Licence: the public API record
  (`https://data.mendeley.com/public-api/datasets/svx74xcrjr?version=3`)
  reports `data_licence.short_name = "CC BY 4.0"`, full name *Creative
  Commons Attribution 4.0 International*, url
  `http://creativecommons.org/licenses/by/4.0`. `download.sh` saves this
  record and `horst.py validate-download` rejects any change to the identity,
  DOI or licence.
- Citation: the dataset DOI above, plus Horst et al. (2019), *Sci. Rep.* 9,
  2391, as requested by the authors.

## Download (about 339 MB of a 717 MB zip)

`https://data.mendeley.com/public-api/zip/svx74xcrjr/download/3` 302-redirects
to a signed S3 URL (`svx74xcrjr-3.zip`, 717,134,623 bytes, ETag
`"11ab4118f2a539ad8932ffe853cb3007-137"`) that expires after 300 s. The
per-file `public-files` URLs return a Cloudflare 403. The outer zip holds 5
members. The one this recipe needs, `Gait_rawdata_c3d.zip`, is the first:
local header at offset 0, 339,154,348 compressed bytes, then a 16-byte data
descriptor. `download.sh` therefore fetches only:

1. the API metadata JSON;
2. bytes `717134262-717134622`: the outer central directory and EOCD (361 B);
3. bytes `0-339154413`: the complete `Gait_rawdata_c3d.zip` member.

Before each range request it re-resolves the redirect, requires HTTP 206, a
`Content-Range` that starts at the requested offset with total 717,134,623,
and the pinned ETag. It appends the chunk to a `.part` file, and resumes by
offset after stalls (`--speed-limit 1024 --speed-time 120`, no `--max-time`).
Validation then pins all 5 outer central-directory entries, checks the local
header and the data descriptor, and stream-inflates the member to match
CRC32 `5e0cbf65` and size 339,700,887. On a CRC or layout failure the member
file is deleted, so the next run refetches it. The TSV exports and the
subject CSV are never fetched.

## Build

`build.sh` (local only) inflates the member to
`extracted/<id>/Gait_rawdata_c3d.zip` with a CRC check, then opens it with
`zipfile` (which checks each member's CRC). Every member must match
`S\d\d_\d{4}_(Gait|Static).c3d`, and all 57 subjects must be present. For
each `*_Gait.c3d`, in sorted order:

- C3D header and parameter section parsed with `struct`: processor byte must
  be 84 (Intel), and `POINT:SCALE < 0` selects float storage.
- Invariants, all of which must hold or the trial is dropped and logged:
  `ANALOG:USED 16`, 4 analog samples per frame, `ANALOG:RATE 1000`,
  `POINT:RATE 250`, `ANALOG:GEN_SCALE 1`, `ANALOG:OFFSET` all 0, the pinned
  16-value `ANALOG:SCALE` vector (Fx/Fy about −130 N/V, Fz −1017 to −1032
  N/V), `FORCE_PLATFORM:USED 2`, `TYPE [3,3]`, and `FORCE_PLATFORM:CHANNEL`
  dims `[8,2]`. The Fz channels are taken from the `CHANNEL` parameter, at
  positions 5–8 of each plate in type-3 order Fx12, Fx34, Fy14, Fy23, Fz1–Fz4,
  which gives analog channels 5–8 and 13–16 labelled `Channel_05`… with unit
  `N`.
- Per frame, the analog block follows `POINT:USED x 4` float32 point words.
  It is sample-major (4 subsamples x 16 channels). The Fz channels are
  gathered into time order.
- Lattice proof, enforced on every value: `c = v * 32768/10` must equal
  `round(c)` **exactly** in float64, and lie in `[-32768, 32767]`.
- Output: `samples/<id>/gait_trial_forceplate_fz_adc_i16/S??_????_Gait.bin`,
  int16 LE, channel-major in the order plate1 Fz1..Fz4, then plate2 Fz1..Fz4.
  Each index row records shape, subject, trial, source CRC, per-channel N/V,
  V/code, min/max and SHA-256.
- A trial that fails the exact lattice is tested for one specific pattern:
  every Fz channel equals `k + f_c`, with integer `k` and a constant
  per-channel fraction `f_c` (deviation below 1e-3 code). Trials that fit
  are logged as `baseline_offset_export` and excluded (see below). Any other
  failure is logged as `off_lattice`.
- Exact payload duplicates are dropped (later member) and logged. The build
  stops if more than 2% of gait trials are non-conforming for any reason
  other than `baseline_offset_export` or duplication, and also stops if
  fewer than 800 trials are retained. Counts and dropped members, with the
  per-channel fractions, go to `filtered/<id>/ingest_stats.json`.

## Why int16 is native here (vs the Fukuchi i16 rejection)

`figshare_fukuchi_forceplate_c3d_i16` was rejected
(`attempts/20260807_rejected_figshare_fukuchi_forceplate_c3d_i16.md`): its
C3D files are float-storage, and writing int16 would have *quantized*
float32 force/moment data that had no demonstrated integer representation.
Its float32 data are already collected as `figshare_fukuchi_forceplate_c3d_f32`.

These files are also float-storage, but Qualisys writes analog channels as
volts equal to `code x 10/32768` for a 16-bit ±10 V board, and
`code x 10/32768 = code x 5 x 2^-14` is exactly representable in float32 for
every int16 code. A probe of all 33 C3D files (static and gait) in the first
8 MB of the inner zip (subjects S01–S02) found **0 off-lattice values out of
about 650,000** analog values on all 16 channels. Every value was exactly an
integer number of codes, so no tolerance was needed (the screener's
`< 1e-3` criterion holds a fortiori). The int16 code is the board's sample,
re-expressed losslessly. `build.sh` re-checks this on every value of every
trial of all subjects and drops any trial that fails. `verify.sh` re-derives
every value with a separate `struct`-based decoder and rejects any
off-lattice value.

### The S42–S57 session is excluded (full-build finding)

On the full build, all 824 gait trials of S01–S41 sit exactly on the
lattice: 10,102,560 Fz values, none off by any amount. All 318 gait trials of
S42–S57 fail it. Those files carry the same QTM version, scale vector,
zero `ANALOG:OFFSET`, rates and plate schema, and they still step in exact
10/32768 V increments. However, each channel of each trial is shifted by a
constant fraction of a code: `v*3276.8 = k + f_c`, with `f_c` a multiple of
0.1 code (for example S42_0002 Fz: +0.3, +0.1, −0.1, +0.2, 0.0, −0.1, −0.3,
−0.2), and the worst deviation from that pattern is 9e-5 code. This points
to a per-trial baseline (zero-offset) subtraction applied at export. Its
integer part is not recorded, so the true ADC code cannot be recovered
exactly. Rounding these values to int16 would be exactly the lossy
quantization that the Fukuchi rejection warns against. They are therefore
excluded and logged, not coerced. `verify.sh` independently confirms that
every excluded trial is off the exact lattice and shows the
constant-fraction pattern.

## Verify

`verify.sh` checks the manifest `sample_count` and `total_size_bytes` against
the index, the CRC of the inner zip, and that the sample directory matches the
index. It checks that the retained members are exactly all `*_Gait.c3d`
minus the logged drops (no statics). For each sample it re-checks the
scale/offset/plate schema/rate, re-derives the codes with an independent
decoder, requires byte equality, and checks shape, min/max and SHA-256
uniqueness. It rejects constant samples, and rejects a degenerate series
(fewer than 256 distinct codes, or one code holding 50% or more of values).

## Scope and character

Realized: **824 gait trials from 41 subjects (S01–S41)**, 10,102,560 int16
values, 20,205,120 bytes. 109 static trials and 318 `baseline_offset_export`
gait trials (S42–S57) are excluded. No `off_lattice`, schema or duplicate
drops occurred. Codes range from −89 to 2,250, with 2,300 distinct values.
About 33% of values lie within ±8 codes (near-zero baseline), with one
stance-phase bump per plate. Every trial peaks above 200 codes.

## Novelty and homogeneity

- `force_plate_signal` exists locally only as the 32-bit Fukuchi
  force/moment family, a different lab, dataset and representation. There
  is no 16-bit force-plate family. The nearest 16-bit shape risk is
  `physionet_gaitndd_fsr_foot_force_i16` (FSR insole stride trains). This
  source has single-stance plate contacts at 1 kHz with long zero baselines.
- One lab, one QTM setup, the same two plates, one ADC lattice and one scale
  vector, pinned across all trials. Only the vertical Fz channels (the same
  physical quantity at 8 plate corners) are in the series. Fx/Fy, with an N/V scale about 8x
  different (about −130 vs about −1026 N/V) and different dynamics, are
  excluded rather than bundled.
