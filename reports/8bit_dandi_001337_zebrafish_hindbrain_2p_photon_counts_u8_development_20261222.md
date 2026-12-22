# DANDI:001337 zebrafish hindbrain raw two-photon photon counts uint8: development

## Outcome

`dandi_001337_zebrafish_hindbrain_2p_photon_counts_u8` is accepted. It holds raw two-photon calcium-imaging photon counts of the larval zebrafish hindbrain from the Haesemeyer lab's custom photon-counting two-photon microscope (NWB device `OSU_2P_1`), published as DANDI:001337 "Fixed hot/cold stim medulla".

This is the first photon-counting two-photon movie in the corpus. Related families already present:

| Family | How it differs |
|---|---|
| `aind_bci_2p_scanimage_trials_i16` | Two-photon movie, but analog PMT int16 codes at 16 bits |
| `dandi_001076_zebrafish_calcium_fluorescence_f32` | Processed ROI traces |
| `dandi_haesemeyer_zebrafish_plaid_fish_heading_f64` | Same lab, but a different dandiset and behaviour floats |
| `empiar_10511_k2_counting_movie_frames_u8` | Sparse counting movie, but electron microscopy |

## Source and rights

- **Source:** DANDI Archive dandiset 001337, published (immutable) version 0.250814.1917. It has 223 NWB files totalling 28,840,969,612 bytes: 13 fish with 10-20 Z planes each, one plane per file.
- **Citation:** Balakrishnan, Kaarthik A; Haesemeyer, Martin (2025), DOI 10.48324/dandi.001337/0.250814.1917. Funded by NIH.
- **License:** the version metadata declares `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`. `download.sh` re-checks both on every run.
- **Access:** anonymous HTTPS. Data comes from the stable S3 blob URLs listed in each asset's `contentUrl`, using HTTP Range only. Every 206 response must carry the pinned DANDI ETag and the exact `Content-Range START-END/<size>`. Per-asset path, size, dandi-etag and sha2-256 are re-checked against `files.tsv` on every run.
- **Subjects:** laboratory zebrafish larvae only. There is no personal data.

## Shape and conversion

**Source field.** `/acquisition/<plane>.tif/data`: an NWB core `TwoPhotonSeries` described "Raw acquisition photon counts".
- Unit `Photon count`, conversion 1.0, offset 0.0.
- Stored as `H5T_STD_U8LE [2576, 512, 512]` in `[161, 32, 32]` chunks with deflate level 4 only.
- Rate 2.3866348448687353 Hz.

**Natural record.** One imaging-plane recording, i.e. one NWB file, which is 675 MB raw. Under the 1 GB cap, each sample is that file's first complete HDF5 time-chunk row: frames 0-160, 67.5 s. That is one stored chunk row cut on the file's own storage boundary. 512/32 is exact, so there are no edge tiles.

**Decoding.** For each file, a standard-library HDF5 v1 reader walks the cached 64 KiB metadata blocks to the dataset. The reader is a verbatim copy of the one in the accepted DANDI recipes. It asserts the following pins:
- description, unit, conversion and offset
- rate
- dtype, shape, chunking and filter pipeline
- exactly one device `OSU_2P_1` and one imaging plane, with location `Medulla`
- the complete 16x16 grid of time-row-0 chunk addresses, all equal to `chunks.tsv`

Each chunk is then inflated to exactly 164,864 bytes, and the tiles are reassembled into C order `[frame, row, col]`. Bytes are copied unchanged.

**Selection.** Content-blind: sorted asset positions `(2i+1)*223//40` for i = 0..19, with all 13 fish asserted. That gives 6 fish once and 7 fish twice. A file that fails a pin stops the run; it is never replaced.

**Download.** 88,752,943 bytes of range data: 205 metadata blocks plus 20 chunk spans holding 74,323,178 bytes of chunk payload.

## Accepted output

| Item | Value |
|---|---|
| Series | `zebrafish_hindbrain_2p_photon_counts_u8` (primary, native_numeric, uint8) |
| Samples | 20, none dropped, 13 fish |
| Sample shape | `[161, 512, 512]` = 42,205,184 values / bytes each |
| Primary bytes | 844,103,680 |
| Aggregate zero fraction | 0.9115; per file 0.7823-0.9788 |
| Max count per file | 7-61; distinct values per file 8-60 |
| Aggregate histogram | 0: 769,383,158; 1: 57,336,075; 2: 11,401,782; 3: 3,398,919; 4: 1,240,168; ...; up to 61 |
| Strict v2 | verdict OK; best_bf 21.10 (top op `zl.sparse_num`); production geomean 20.42; gap -1.06% |
| Nearest family | local `dandi_001201_link_utah_threshold_crossings_u8`, fdist 0.158 (d_bf not computed). Its training-pool copy: fdist 0.385, d_bf 1.05 |
| Next nearest | cloudnet target classification (0.235, d_bf 0.66); CMS Electron_lostHits (0.264, d_bf 0.72) |
| Flags | no redundant series, no sibling clones, no interleave warning |
| Fill warning | mode share 0.93, explained below |

**Fill warning.** The mode is zero: no photon detected during the ~1.6 µs pixel dwell. These are genuine physical zeros, not padding, and `missing_value_policy` documents them.

## Judge checks

- **Mechanics:** `python3 tools/autocollect/gate.py staging/<id>` reports PASS with no warnings. `scripts/__pycache__` is regenerated on every run because `python3 -I` ignores `PYTHONDONTWRITEBYTECODE`. It is gitignored and harmless.
- **Reproducibility:**
  - `bash verify.sh` passed in 32 s, and the self-test passes, including 13 corrupted-structure cases.
  - All 20 samples were re-derived byte-exact with plain zlib and an independent reassembly loop. Index fields, duplicates, constant samples, stray files, fish coverage and manifest totals all check out.
  - `build.sh` is offline. The decode scripts contain no network code.
- **Independent source check:**
  - I fetched the Neurosift LINDI index for two selected files the builder had not cross-checked (c21e66ed, Fish95 Z4; 95c2d7f8, Fish73 Z14). In both, 256/256 chunk refs equal `chunks.tsv`. `.zarray` and `.zattrs` confirm `|u1`, `[161,32,32]`, zlib-4, unit 'Photon count', conversion 1.0 and offset 0.0.
  - I range-fetched 4 tiles straight from the S3 blobs (Fish95 ×2, Fish91, Fish73) and inflated them. All match the built samples, with 0/5152 rows differing in each.
- **Bytes:**
  - Per-frame nonzero counts are stable from frame 0 (no blank lead-in), with slow drift and a stimulus-related rise late in the row.
  - No sample has a duplicate frame.
  - Time-summed column profiles show a central brain region and low, nonzero dark counts at the edges, with no flyback padding.
  - The histogram decays monotonically, as photon counting should.
- **Rights:** I fetched the version JSON myself: `license: ['spdx:CC-BY-4.0']`, `dandi:OpenAccess`, 223 files. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` returns 0 matches. `novelty.py --url` crashed on a malformed bracketed URL in an existing recipe (a tool bug), so I grepped for 001337/001339 by hand: the only hits are incidental substrings.
  - The vocabulary and the downstream u8 pools hold no two-photon photon-count family.
  - Strict v2 is OK. Nearest fdist is 0.158, against an electrophysiology threshold-count family, and it is not a clone on compression.
- **Homogeneity:** one rig, rate, shape, chunking, filter, unit and lattice. Genotype and indicator are identical in all 20 files. Planes vary only in depth and brightness.
- **Volume:** 20 natural single-file prefixes at 84% of the cap, fetched with an 88.75 MB download. More files would exceed the cap at one chunk row each.
