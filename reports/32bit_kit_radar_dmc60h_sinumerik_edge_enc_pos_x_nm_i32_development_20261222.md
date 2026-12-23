# KIT RADAR DMC 60 H SINUMERIK Edge X-axis encoder position int32 development

## Outcome

Accepted `kit_radar_dmc60h_sinumerik_edge_enc_pos_x_nm_i32`. It holds the measured position of the X feed axis of a DMG Deckel Maho DMC 60 H horizontal machining centre (KIT wbk, Siemens SINUMERIK 840D sl), traced at 500 Hz by the SINUMERIK Edge app through whole milling experiments. One sample is one experiment.

This is closed-loop feedback from the axis's direct linear scale, published as `ENC_POS|1`. The nearest local families are `nist_ammt_overhang_x16_xypt_galvo_command_xy_i32` and `hf_kpoc_fdm_gcodes_prusaslicer_toolpath_x_um_i32`, and both are commanded, noise-free paths. Strict v2 rates the family STRONG: nearest family `tr_ood:mod_i_f32` at fdist 0.4026, and the production model does 11.81% worse on it (`gap_pct` -11.81%). Novelty kind: new quantity in a known modality (position trajectories), from a new archive.

## Source and rights

- Source: Ströbel, Kuck, Oexle, Kader (2025), *A Multimodal Dataset for Process Monitoring and Anomaly Detection in Industrial CNC Milling*, KIT RADAR4KIT, doi:10.35097/hvvwn1kfwf7qt48z, version 1. Data descriptor: PMC12621317.
- Packaging: one uncompressed 44.6 GB BagIt tar. `data/dataset/Data.zip` (44,584,069,153 bytes, ZIP64, 434 entries) starts at tar offset 17920. Only byte ranges are fetched.
- Pinned:
  - tar bytes 0..17919, sha256 `72dc8f51…7391fb5`;
  - the last 64,441 bytes of Data.zip (the central directory), sha256 `95921546…be6ae5`;
  - `members.tsv` with CRC-32, sizes and offsets of all 33 `*_hfdata.csv` members.
- License: CC BY 4.0. The landing page says "Dieses Werk ist lizenziert unter CC BY 4.0", and the archive's RADAR metadata XML declares `<controlledRights>CC BY 4.0 Attribution</controlledRights>`. download.sh checks both; verify.sh re-checks the pinned metadata.

## Shape and conversion

- **Natural record:** `Data/Dataset/<part>/<EXP>/processed_data/<EXP>_hfdata.csv`, one row per 2 ms controller CYCLE.
- **Column:** chosen by the exact header name `ENC_POS|1`, because its position varies between files (1, 5 or 37). The data paper confirms axis 1 = X.
- **Conversion:** decimal-mm tokens have at most 6 decimals and are converted exactly to integer nm, with integer arithmetic in build and `decimal.Decimal` in verify. A value finer than 1 nm or outside int32 is fatal.
- **Order and decoding:** rows are kept in CYCLE order, with no trimming, resampling or tiling. Members are stream-inflated with size and CRC-32 checked against the pinned central directory; the inflated CSVs never touch disk.
- **Missing values:** an empty or NaN cell skips the row and is counted; more than 0.1% per experiment is fatal. Realized: 0 missing cells and 0 CYCLE gaps in all 31 experiments.
- **Excluded:** IM-01R-A03 and IM-01R-A04. Their data rows carry 49 fields under a 61-name header, so the column can't be mapped by name.
- **Not emitted:** Y/Z axes, spindle, DES_POS, CTRL_POS, ENC1_POS and ENC2_POS (sibling or duplicate series), and the companion CMX 600V dataset (different machine).

## Accepted output

- Experiments published: 33 (17 impeller, 9 injection-mould, 7 thermoforming).
- Primary samples: 31.
- Primary values: 6,928,359.
- Primary bytes: 27,713,436 (int32, little-endian).
- Sample sizes: minimum 57,065 values (TF-03-A02), median 168,569 (IMP-11), maximum 610,343 (IM-01R).
- Value range: -60,500,076 to 45,695,354 nm.
- Distinct values per sample: 22,805 to 371,260. Mode share: 0.54% to 4.54%.
- Download: 825,522,244 compressed member bytes plus about 140 KB of metadata.
- Aggregate SHA-256 of the samples concatenated in index order: `2fea48b40607ec86988a70188116d6cc1a78f152760751b5b36b76b8387d0640`.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and it exited 0. All 31 samples were re-derived by independent code and matched byte for byte. `build.sh` and its scripts use only local files.
- **Bytes:** read with struct from 7 samples.
  - The values use 6-7 distinct top bytes, so 32 bits is the honest width.
  - Step sizes sit on the ~9.77 nm encoder grid.
  - Median |step| is 0.4-11 µm per 2 ms. The largest step is 0.80 mm per 2 ms, i.e. a 24 m/min rapid move.
  - The share of rows at rest is 3-21%, and the longest run of repeated values is 14.
- **Measured, not commanded:** I inflated member prefixes. `ENC_POS|1 == ENC2_POS|1` in all 34k rows checked, and it differs from `DES_POS|1` by a median of 0.2-68 µm.
- **Exclusion:** confirmed with my own 64 KiB range probe of IM-01R-A03: 2,764 rows, all with 49 fields under a 61-name header.
- **Repeat runs:** they share toolpaths (aligned mean difference 130-200 nm for the IM-01R and IM-01F variants). Joint xz compression saves only 0.4-9.2%, so they are separate physical runs.
- **Rights:** the landing page shows CC BY 4.0 with no embargo. The paper confirms the axis mapping and the list of 33 experiments.
- **Novelty:**
  - No URL or DOI match in `datasets/`, `attempts/` or `pipeline/`.
  - Term matches are only Bosch CNC vibration and Mendeley milling force, which are different quantities.
  - Breadth-key queries return 0/0/0.
  - `novelty.py --url` crashes on an unrelated corpus entry ("Invalid IPv6 URL"), so I grepped for the host and DOI instead.
- **Strict v2:** no redundant, sibling, fill or interleave flags.
