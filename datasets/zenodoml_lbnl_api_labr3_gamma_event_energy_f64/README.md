# LBNL associated-particle-imaging active neutron interrogation: per-event calibrated LaBr3 gamma-ray energy (float64)

This recipe collects the per-event calibrated gamma-ray energy recorded by the
LaBr3 detectors of LBNL's associated-particle-imaging (API) 3-D elemental
imager. The imager uses a DT neutron generator whose 3.5 MeV alpha particles
tag each 14 MeV neutron on a position-sensitive alpha detector, and LaBr3
detectors that record the gamma rays from the resulting neutron interactions.
Data: M. Ayllon Unzueta & A. Persaud, *An in-situ 3D elemental imager for
planetary missions based on active neutron interrogation*, Zenodo 2025,
[10.5281/zenodo.16755967](https://doi.org/10.5281/zenodo.16755967), CC BY 4.0.

| series | source column | meaning |
|---|---|---|
| `gamma_event_energy_mev_f64` | `energy` (Parquet DOUBLE) | calibrated deposited gamma-ray energy of every alpha-tagged event, in stored event order (MeV, inferred) |

One sample is one calibration segment of an acquisition run file
(`RUN-2024-08-21-000NN-00001-pandas.parquet`): the run's `energy` rows over
which `energy` is a single-valued function of the channel `energy_orig`. Ten
runs are one segment each, so the sample is the whole run. Three runs (00012,
00013, 00018) switch once, mid-run, to the same calibration curve shifted by a
constant channel offset (163, 38 and 83 channels), and each is split at that
row into two samples (see Homogeneity checks). All 13 run files of the deposit
are taken, which is the full published population: 16 samples, 50,161,752
values (every row of every run), 401,294,016 bytes. The deposit has no further
runs, so the recipe has no way to reach more samples.

Novelty: this is a new quantity for the corpus. Calibrated per-event gamma
spectroscopy energies have no local or downstream family. The closest
vocabulary types are `particle_detector_pulse_height` (raw u8/u16 codes) and
`gamma_binned_counts` (u16 histograms), both at other widths. The nearest
64-bit material in shape is the accepted affine-ADC-lattice float64 families
(DANDI sniff, NREL load cell, NIST gyro) and the WIBS nonlinear-calibration
dictionary. This series is also a calibrated lattice of integer channels, so
Strict v2 may flag a collision with one of them. Measured on the realized
output: the union of all 50.2M values is exactly 65,536 distinct doubles
(61–65k per sample), i.e. `energy` is one fixed, smooth, slightly quadratic
function of a 16-bit ADC code, shared by every run (the per-segment
ADC-to-table alignment differs, which moves the energy scale by up to ~1–2%,
see Homogeneity checks); adjacent levels are 1.300e-4 to 2.620e-4 MeV apart
and 0% are float32-exact. It is a
nonlinear 16-bit dictionary rendered as full-mantissa float64, the same
structural kind as the WIBS dictionary, not continuous noise.

## Source and access

- License: the DataCite rightsList for the DOI says `cc-by-4.0` (SPDX, CC BY
  4.0 legalcode), and `download.sh` checks it again along with the DOI, title
  and creators. The hash-pinned Hugging Face mirror card also says
  `license: cc-by-4.0` and `Original License: cc-by-4.0`, and keeps the
  authors and DOI. Attribution: Ayllon Unzueta & Persaud (LBNL),
  doi:10.5281/zenodo.16755967.
- zenodo.org answers HTTP 403 to the collection network (checked 2026-12-23
  on `zenodo.org/api/records/16755967`). The files are therefore read from
  the Hugging Face mirror `Zenodo-ML/In-Situ-3D-Elemental-Imager-Planetary-Missions-Active-Neutron-Interrogation`
  at revision `5e6c9adef4e3fa791275ff2e13053480b1dc9212`. This mirror stands
  in for the Zenodo record, but it is **not a byte mirror**: its import
  commit `5e6c9ade…` (2026-11-24T03:29Z, "Import Zenodo dataset 16755967")
  re-encoded 12 of the 13 files (footer `created_by` `parquet-cpp-arrow
  version 26.0.1`, ZSTD, 824,686-row row groups). Only
  RUN-2024-08-21-00020 keeps the authors' original encoding
  (`parquet-cpp-arrow version 16.1.0`, SNAPPY, 1,048,576-row row groups).
  All 13 footers keep the authors' pandas metadata (creator pyarrow 16.1.0,
  pandas 2.2.2, RangeIndex start 0 / stop `num_rows` / step 1, `energy`
  numpy_type float64), and `scripts/lbnl.py` (`check_provenance`) pins and
  checks all of it, including each run's `created_by`. Arrow re-encoding of a
  DOUBLE column is lossless and the RangeIndex pins the row order, so the
  float64 values and their order are expected to be the authors'. The file
  bytes and sizes are not Zenodo's, and they cannot be compared with Zenodo
  from this network. `download.sh` checks the mirror tree at that
  revision: it must list exactly the 13 pinned run files, with the sizes and
  LFS sha256 oids in `files.tsv` (2,183,242,618 bytes in total). The full
  Zenodo file listing cannot be compared from here because of the 403. The
  deposit also has Python plotting scripts and a README, which the mirror
  does not carry.
- The authors wrote the files from pandas frames with pyarrow 16.1.0; as
  mirrored, 12 are Arrow 26.0.1 re-encodings (see above). Schema: `dt` DOUBLE, `A`–`D` INT64, `energy` DOUBLE, `energy_orig` DOUBLE,
  `LaBr[y/n]` BOOLEAN, `X`/`Y`/`Z` DOUBLE, all OPTIONAL. There are 2–10 row
  groups per file (824,686 rows each; 1,048,576 in RUN-00020). 12 files are
  ZSTD and RUN-00020 is SNAPPY.
- `download.sh` never fetches a whole file. For each run it range-fetches the
  footer (the last `footer_bytes` bytes, sha256-pinned in `files.tsv`). It
  then fetches the `energy`, `energy_orig` and `LaBr[y/n]` column chunks
  listed in `chunks.tsv`: 204 chunks (68 row groups × 3 columns), 233,525,711 bytes, of which 125.0 MB
  are `energy`. `chunks.tsv` was generated from the footers with
  `scripts/lbnl.py plan`, and every download, build and verify run compares
  it against the footers again. Range GETs use `curl -fL` (302 to the HF CDN),
  must answer 206 with the exact length, and resume a partial chunk from its
  missing tail. They are bounded by stall limits, not `--max-time`. Each chunk
  is then fully decoded and checked.

## Homogeneity checks

- `LaBr[y/n]` is True on every row of every run. The footer min/max
  statistics and the decoded column (PLAIN booleans) are both checked. A False
  row is fatal; the recipe never drops or mixes such rows silently.
- Calibration segments. Rows are scanned in stored order with an
  `energy_orig` → `energy` map; the first row whose channel already maps to a
  different energy opens a new segment. Every sample is one segment, so no
  sample mixes two channel → energy maps. Ten runs have one segment. Runs
  00012, 00013 and 00018 have exactly two, split at rows 3,801,019,
  3,501,265 and 1,389,580 (pinned in `scripts/lbnl.py` `EXPECTED_SPLITS`;
  re-derived on every build and verify). Each switch is fatal unless it is a
  rigid recalibration: both segments ≥ 100,000 rows; ≥ 10,000 shared channels,
  of which none keeps its energy (in the data: 62,467 / 61,790 / 59,954
  shared, 0 kept); and the new segment's energies equal the old segment's
  energies at one constant integer channel offset for ≥ 90% of its channels
  (in the data: offset 163 / 38 / 83 for 100% of the matched channels). The
  boundary is sharp: the row just before each split positively matches the old
  map, and no row after it matches the old map. `verify_samples.py`
  re-derives this with separate sort/bisect code: each segment single-valued,
  the first row of each later segment conflicting with the previous segment
  (so the split is exactly the first conflict), no channel kept, one offset.
  Each segment's `energy_orig` spans exactly 65,534–65,535 channels starting
  at a segment-specific offset (0 to 310, −47 in one). The 65,536-level
  table is shared, but the ADC-to-table alignment changes at each split, so
  spectral lines move in the `energy` column itself. Background-subtracted
  H 2.22 / C 4.44 / O 6.13 MeV line centroids measured by the acceptance
  judge: run 00012 cal1 2.205 / 4.464 / 6.109 MeV and cal2 2.179 / 4.418 /
  6.059 MeV, about 1% lower. Run to run they range from 2.216 / 4.471 / 6.127
  (run 00010) to 2.173 / 4.419 / 6.090 (run 00026). So the split isolates a
  real ~1% gain step. The step lies within the run-to-run spread, and the
  family remains one unit, one scale and one lattice. All segment maps are
  monotone (0 breaks). Per-sample
  `row_start`, `row_end`, `calibration_segment`, `calibration_segments_in_run`,
  `channel_offset_vs_previous_segment`, `calibration_channels` and
  `calibration_monotone_breaks` are recorded in the index.
- All runs index one calibration table, offset per segment in channel space:
  `energy_orig` spans 136–65,669 in RUN-00020 and 302–65,836 in RUN-00025,
  while both map onto 0.0335–12.878 MeV; the union of all samples' values is
  exactly 65,536 doubles. The step grows from about 1.30e-4 MeV/channel at the
  low end to about 2.5e-4 MeV/channel near 11 MeV, a slightly quadratic
  calibration. Everything is one instrument, one acquisition day, one unit and
  one generation process.
- The unit MeV is inferred, not stated in the mirror metadata. It rests on the
  0.034–12.88 range and on background-subtracted line centroids at the H 2.22,
  C 4.44 and O 6.13 MeV lines expected for DT-API interrogation (above), plus
  the C single-escape peak near 3.93 MeV.

## Conversion

Every row group's `energy` chunk is decoded to DOUBLEs in row order. The row
groups of a run are concatenated in file order; they are Arrow write batches,
not natural records. The values are written bit-for-bit as little-endian IEEE
754 float64, one file per calibration segment (`run_000NN_calK.bin`; rows
`[row_start, row_end)` of the run), with no rescaling, rounding or filtering. 0% of
the values are float32-exact, so float64 is the native width. The decoded
min/max of every row group must equal the footer statistics bit for bit, and
the value counts must equal the footer `num_rows`. The following are fatal:
nulls, NaN/inf, energies outside (0, 20) MeV, non-integer `energy_orig`,
LaBr = False, calibration switches that are not a global rigid channel shift
(or that differ from the pinned split rows), segments under 100,000 rows, and
samples with fewer than 1,000 distinct values.

Columns not emitted:
- `energy_orig`: an integer digitizer channel stored as DOUBLE (an integer
  widened to float64, range about −47 to 65,845). It is fetched only for the calibration check.
- `A`–`D`: INT64 corner charges of the alpha detector that never exceed about
  39k (hollow at 64 bits). Not fetched.
- `dt` (alpha–gamma time of flight) and `X`/`Y`/`Z` (reconstructed positions):
  separate quantities. They are not collected here and should not be added
  later as sibling series of this recipe without their own homogeneity
  review. Not fetched.

## Parser

`scripts/lbnlpq.py` is the accepted QuaLiKiz/ORFEO pure-stdlib reader. It
covers the Thrift compact footer, a PLAIN dictionary page, RLE_DICTIONARY v1
pages through the RLE/bit-packed hybrid, and PLAIN fallback pages. It adds
the raw snappy decoder of the accepted ColliderML recipe, a `zstd` CLI
fallback for when `compression.zstd` (Python 3.14) is missing, and
PLAIN/RLE BOOLEAN decoding. On Python < 3.14 the self-test compresses its
synthetic ZSTD chunks with the `zstd` CLI, so Python 3.14 or the `zstd` CLI
is needed. `scripts/selftest_pq.py` builds synthetic ZSTD and
SNAPPY chunks with an independent Thrift writer, hybrid encoder and snappy
encoder. The chunks include a dictionary page, mixed RLE and bit-packed
indices, a PLAIN fallback page, subnormals and −0.0, plus PLAIN and RLE
boolean pages. The self-test checks bit-exact decoding, the zstd CLI fallback,
the footer provenance pins (`created_by`, pandas RangeIndex and float64 dtype),
the calibration-segmentation rule (a clean rigid shift is split at the right
row; a partial switch, a non-rigid gain change and a short segment are
rejected), the energy checks, and rejection of truncated or
size-inconsistent chunks. `build.sh` and `verify.sh` run it first.
`scripts/verify_samples.py` re-checks the LaBr and calibration policies with
separate, sort-based code. It also checks the sample bytes, every index field
(min/max and distinct counts from the stored doubles) and the manifest counts.
It decodes Parquet with the same reader, which is cross-checked by the
self-test.

## Run

```bash
bash staging/zenodoml_lbnl_api_labr3_gamma_event_energy_f64/download.sh   # ~233.7 MB of range requests
bash staging/zenodoml_lbnl_api_labr3_gamma_event_energy_f64/build.sh
bash staging/zenodoml_lbnl_api_labr3_gamma_event_energy_f64/verify.sh
```

Logs go to `.data/logs/zenodoml_lbnl_api_labr3_gamma_event_energy_f64/`.
Samples go to `.data/samples/<id>/gamma_event_energy_mev_f64/run_000NN_calK.bin`.
The index is `.data/index/<id>/samples.jsonl`, with extra fields:
`source_file`, `run`, `run_rows`, `run_row_groups`, `calibration_segment`,
`calibration_segments_in_run`, `row_start`, `row_end`,
`channel_offset_vs_previous_segment`, `distinct_values`,
`calibration_channels`, `calibration_monotone_breaks`, `energy_orig_min`,
`energy_orig_max`, `min`, `max` and `sha256`.

## Caveats

- This is a third-party mirror that re-encoded 12 of the 13 Parquet files.
  The license grant is the Zenodo deposit's, confirmed through DataCite. The
  values are expected to be the authors' because the preserved pandas
  metadata and the lossless DOUBLE re-encoding imply it, but the mirror file
  set and bytes cannot be compared against Zenodo directly from this network.
- There are only 16 samples (13 runs, three of them split at a recalibration),
  all from one acquisition day, because that is the whole population. Samples
  range from 1.39M to 4.93M events (11–39 MB each).
- The values are a deterministic calibration of an integer channel, published
  by the authors as float64 MeV. They form one global 65,536-level nonlinear lattice
  (a fixed function of a 16-bit ADC code), not continuous noise.
- The reason for the mid-run channel shifts in runs 00012/00013/00018 is not
  documented; a gain drift (~1% at the run 00012 split) or a baseline
  re-alignment of `energy_orig` is the likely reading.
- Events are kept in stored order, presumably acquisition order; this is not
  documented.
- No per-chunk hash is published. Integrity rests on the pinned whole-file LFS
  oids (tree check), the sha256-pinned footers, exact lengths, and full-decode
  size, count and statistics checks.
