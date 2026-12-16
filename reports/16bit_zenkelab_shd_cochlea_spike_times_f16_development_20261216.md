# SHD cochlea-model spike firing times (float16): development report

## Outcome

Accepted `zenkelab_shd_cochlea_spike_times_f16` from the official Zenke Lab release of the Spiking Heidelberg Digits (SHD) v1.0 data set.

The SHD files store spike trains of about 10k spoken digits: "zero" to "nine" in English and "null" to "neun" in German, from 12 speakers. A published 700-channel `lauscher` cochlea model produced them from the Heidelberg Digits recordings (hydrodynamic basilar membrane, transmitter-pool hair cells, bushy cells). Each utterance's firing times are stored upstream as a native IEEE binary16 variable-length array.

This is the corpus's first spike or event-timestamp family at 16 bits. The only other spike-time family is `dandi_000021_allen_npx_unit_spike_times_f64`: per-unit Neuropixels spike times from real neurons, at 64 bits. This recipe differs in source, generation process, width and structure: one pooled, time-sorted list per utterance with heavy exact repeats. It is labelled `new_source`, not `new_modality`, because spike-time lists already exist at 64 bits.

## Source and rights

- Source: <https://zenkelab.org/datasets/shd/> (formerly compneuro.net), anonymous HTTPS.
- `shd_train.h5.gz`:
  - 130,839,480 B, md5 `d47c9825dee33347913e8ce0f2be08b0`.
  - Decompressed size (ISIZE) 268,826,085 B.
  - HDF5 sha256 `2bddb4bd46732f09982b7d1631b7c29c19853c73d3d240e3eb32bba909bdd6c1`.
- `shd_test.h5.gz`:
  - 38,137,408 B, md5 `3062a80ec0c5719404d5b02e166543b1`.
  - Decompressed size (ISIZE) 78,719,235 B.
  - HDF5 sha256 `47d8621a092cb483bea9448a93c0a3375a6726d370045090c2f7a77f70f95df3`.
- Both md5 values are cross-checked against the upstream `md5sums.txt`.
- License: CC BY 4.0. The upstream `README.md` is pinned at sha256 `4cad14db…07bc`. It states "The data sets are licensed under the Creative Commons BY 4.0 license", which covers the SHD/SSC HDF5 files. The `LICENSE` file it mentions returns 404, so the README sentence is the evidence.
- Citation: Cramer, Stradmann, Schemmel, Zenke, IEEE TNNLS 2020, doi:10.1109/TNNLS.2020.3044364.
- Personal data: the per-speaker `extra/meta_info` (gender, age, height) is never read. Only integer speaker ids 0–11 and digit labels 0–19 are copied into the index, as metadata.

## Shape and conversion

- Natural record: one utterance, i.e. one row of the PyTables VLArray `spikes/times`. Each sample is that row's firing times across all 700 channels, in the stored non-decreasing order.
- Decoder: `scripts/shd_h5.py`, pure standard library.
  - Superblock v0, old-style groups, v1 object headers.
  - v1 chunk B-tree; shuffle (element size 16) and deflate, with chunk filter masks honoured.
  - Each 16-byte `hvl_t` is resolved to a GCOL global-heap object, whose bytes are copied verbatim.
- Datatype pin: the on-disk datatype message is pinned byte for byte as vlen of IEEE binary16, little-endian, so `float_format = "ieee754"`.
- Value policy (fatal): NaN/Inf, a set sign bit, a time above 10 s, a row that is not non-decreasing, a heap-size mismatch, or row counts or datatype differing from the pins.
- Drop rule: rows with fewer than 2 spikes or a single distinct time are dropped. None occur.
- Not emitted:
  - `spikes/units` (channel ids 0–699);
  - the SSC files, `hd_audio`, and the `.zip` duplicates.

## Accepted output

| Quantity | Value |
| --- | --- |
| Source rows | 10,420 (train 8,156, test 2,264) |
| Primary samples | 10,420 (no rows dropped) |
| Primary values | 82,625,050 (train 63,993,588, test 18,631,462) |
| Primary bytes | 165,250,100 |
| Values per sample | min 2,410, median 7,706, max 16,257 |
| Time range | 0.0 to 1.369140625 s |
| Per-row maximum time | 0.233–1.369 s, median 0.703 s |
| Consecutive equal words, whole series | 0.690 |
| Consecutive equal words, per row (1 in 25 rows) | 0.39–0.85 |
| Download | 168,981,873 B (kept/download ratio about 0.98) |

Strict v2 measured the series STRONG:
- nearest family: `tr_train:appl_temp`, fdist 0.809;
- best_bf 11.74 with top op `zl.delta_int`;
- gap_pct -2.94.

It reported no redundant, sibling, fill or interleave flags.

Documentation note: the recipe README says the rows hold "2.6 k to 14.7 k spikes". The realized range is 2,410 to 16,257, the figures in the table above.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings. I re-ran `verify.sh`; it exited 0, re-decoding all 10,420 rows and re-checking byte identity, index fields, floors and manifest counts.
- **Local-only build:** `build.sh` runs only `selftest.py` and `build.py` on local downloads. A grep for curl, urllib and http found no network use and no credentials.
- **Independent decode check:** I scanned both extracted HDF5 files for GCOL collections without the recipe's B-tree code: 1,699 + 5,794 collections holding 4,528 + 16,312 objects.
  - Every times object matched an emitted sample by sha256: 2,264/2,264 test and 8,156/8,156 train.
  - Every other object is the paired `units` object (all values below 700), with identical length multisets.
  - The decode is complete and exact.
- **Bytes:** I inspected them with `struct`.
  - More than 99% of exponent fields are in 10–14 (2⁻⁵..2⁻¹ s), which is genuine binary16, not bfloat16.
  - Every row starts at 0.0 and is non-decreasing. No samples share a sha256.
  - Most deltas are 0–2 ulps.
  - `test_00000` reproduces the scout anchor: 11,273 values starting 0.0, 0.001625, 0.001625, 0.002375.
- **Rights:** I read the downloaded README's license sentence. I probed the upstream directory listing and confirmed that `LICENSE` returns 404.
- **Novelty:**
  - `novelty.py --url` (SHD URLs, compneuro.net, zenkelab) found no match outside this recipe.
  - `--type`, `--instrument` and `--archive` returned 0/0/0.
  - The term search hit only the DANDI f64 spike times and the TUM-VIE u16 pixel addresses.
  - The `--list-width 16` and `--vocabulary` listings have no spike or event-timestamp family.
- **Model-generated data:** accepted as native published simulation output, following the CaloChallenge, Tennessee Eastman, PILArNet and The Well precedents. It is the upstream's versioned benchmark representation, not a local numericization.
