# OpenNeuro ds004973 CW-fNIRS detector amplitude float64 development

## Outcome

Accepted `openneuro_ds004973_cw_fnirs_adc_lattice_amplitude_f64` from the immutable OpenNeuro ds004973 snapshot 1.0.1, "An fNIRS dataset for driving risk cognition of passengers in highly automated driving scenarios" (Zhang et al.).

This family is distinct from the accepted `openneuro_ds007738_wholehead_cw_fnirs_intensity_f64`. That recipe is a 1134-channel whole-head array at about 9 Hz, in arbitrary units, with 30-70% distinct values per run, kept time-major. This recipe is an 8-source / 2-detector prefrontal probe at 50 Hz, in volts, whose values sit on a quantized, non-dyadic ~2^-16 V lattice (0.23-2.99% distinct values per run). It is emitted channel-major. Novelty kind: new content in a known modality.

## Source and rights

- Source: the public OpenNeuro S3 bucket `s3.amazonaws.com/openneuro.org/ds004973/` (anonymous HTTPS).
- Snapshot: 1.0.1. `CHANGES` heads with `1.0.1 2024-02-17 - add cite`.
- License: CC0. `dataset_description.json` declares `"License": "CC0"` and `"DatasetDOI": "doi:10.18112/openneuro.ds004973.v1.0.1"`. `download.sh` re-checks the license, the DOI, the dataset name and the `CHANGES` head on every run.
- Pinning: the 62 collected SNIRF objects are pinned by key, size and single-part MD5 ETag in `runs.tsv` (732,349,028 bytes). Each must also have an HDF5 superblock EOF address equal to its size.
- The listing check requires the set of task 1-4 SNIRF keys to equal `runs.tsv` plus `excluded_truncated.tsv` exactly.
- Personal data: only optical amplitudes are emitted, and `participants.tsv` is never fetched.

## Shape and conversion

Each natural record is one complete task-run SNIRF file. The recipe uses the pure-stdlib HDF5 reader adapted from the accepted ds007738 recipe and resolves `/nirs/data1/dataTimeSeries` through it. That dataset is an unfiltered H5T_IEEE_F64LE (T x 16) matrix stored as a single chunk.

The structure is strictly validated:

- root links;
- `formatVersion` is 1.0;
- `/nirs/data1` holds exactly `dataTimeSeries`, `time` and `measurementList1..16`;
- the pinned channel table (sources 1-8, detector 1 for sources 1-4 and 2 for sources 5-8, wavelength index 1 then 2, dataType 1);
- wavelengths (757, 844);
- a uniform 0.02 s time grid.

The stored 64-bit patterns are copied unchanged and de-interleaved to channel-major order: all T frames of measurementList1, then measurementList2, through measurementList16. The index records `sample_shape` [16, T]. The time vector, the aux traces, the probe geometry and the metaDataTags are not emitted.

Scope is every complete task 1-4 run; tasks 5-12 are out of scope, and all complete runs would come to about 1.0 GB, at the cap. 14 task 1-4 objects are truncated uploads, whose HDF5 EOF address exceeds the object size; they are pinned in `excluded_truncated.tsv` and never fetched. A pinned drop rule removes a run whole for any of:

- a NaN or Inf value;
- T < 3000;
- a channel with fewer than 20 distinct values;
- a channel where one value covers more than 50% of frames.

The rule removed exactly one run: sub-16 task-3, whose channel 10 has 11 distinct values and a 62.8% modal value.

## Accepted output

- Runs downloaded: 62 (732,349,028 bytes)
- Runs dropped by rule: 1 (sub-16 task-3)
- Truncated objects excluded: 14
- Primary samples: 61, from 20 subjects (task 1: 15, task 2: 13, task 3: 15, task 4: 18)
- Primary values: 39,605,552
- Primary bytes: 316,844,416
- Frames per sample: 37,133 to 58,989
- Values per sample: minimum 594,128, median 623,584, maximum 943,824
- Distinct fraction per sample: 0.2283% to 2.9872%
- float32-exact values: 0
- NaN/Inf values: 0
- Aggregate content SHA-256: `b8296d19371a7630510db0f80b02a3b27184351d786c786eddee088dc2fc5ad7`
- Strict v2: STRONG. Nearest family is `imap_codice_l1b_lo_start_a_singles_rate_f64` at fdist 0.4132. best_bf is 15.90 via `zl.tokenize_numeric_sorted` and gap_pct is -6.91. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate and verify.** `gate.py` passed with no warnings. I ran `verify.sh` myself and it passed with the same content SHA-256. `build.sh` reads only local `.data` files.
- **Independent decode.** I bypassed the recipe's reader for 9 files spread across subjects and tasks. Reading T x 16 doubles at file offset 33,980 and transposing them reproduces the emitted samples byte for byte. T = (size - 456,234) / 280 holds exactly.
- **Lattice and width.** The values are near-integer multiples of 2^-16 V. The residuals vary by level, from about -0.0001 to -0.06 codes, so there is no constant scale and no exact integer code behind the values. No value is float32-exact. Native float64 is therefore the honest lossless width, and the manifest discloses the lattice.
- **Genuine signal.** A Goertzel scan shows a cardiac peak near 1.15 Hz, 20 to 80 times the band median, plus 0.1 Hz Mayer-wave energy. Adjacent-value repeats are uniform across mod-2 and mod-5 phases, so the data were not sample-and-hold upsampled.
- **Degeneracy.** Values above 0.9 V (saturation) are 261 of 39.6M (0.0007%), and 1,608 values sit at the 2^-16 floor. There are no duplicated channels within a sample and no 64-value window shared between runs. All 61 sample hashes are unique.
- **Rights.** I fetched `dataset_description.json` live and it still declares CC0 and the 1.0.1 DOI.
- **Truncation claim.** I range-probed one excluded object, sub-5 task-1. Its HDF5 EOF is 12,285,394, which exceeds its 9,713,588-byte size, and its ETag matches the pin.
- **Novelty.** The term search finds no ds004973 anywhere in the corpus layers. `novelty.py --url` crashes on an unrelated urlparse IPv6 bug, so I grepped the manifests for the source host and path by hand and found no match. The only other fNIRS material is the ds007738 family and its downstream channel splits, which Strict v2 places further away than the IMAP neighbour.
