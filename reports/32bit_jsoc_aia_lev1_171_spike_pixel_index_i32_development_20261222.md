# SDO/AIA level-1 171 Å despike pixel-address int32 development

## Outcome

Accepted `jsoc_aia_lev1_171_spike_pixel_index_i32` from the Stanford JSOC DRMS series `aia.lev1_euv_12s`.

When the JSOC pipeline converts an AIA EUV level-0 image to level 1, it removes cosmic-ray, energetic-particle and radiation-belt hits. Each pixel it replaces is stored in the record's `spikes` segment, an `NSPIKES x 3` int32 image:

- Row 0: linear CCD address `y*4096 + x`.
- Row 1: original DN.
- Row 2: replacement DN.

This family emits row 0 only: one sample per 171 Å full-exposure record.

How it relates to other families:
- It is distinct from the accepted `nasa_sdo_aia_synoptic_i32`, which holds synoptic image pixels from a different product.
- It is distinct from the `jsoc_hmi_*` families, which come from other series and segments.
- It shares its modality (sparse detector-hit linear addresses on a 4096 lattice) with `empiar_13527_falcon4i_eer_electron_event_index_u32`. Its source, physics and statistics differ: about 100x sparser, 3 despike-pass runs, and particle-track motifs.

## Source and rights

- **Source:** JSOC `aia.lev1_euv_12s`, segment `spikes`, `WAVELNTH` 171.
- **Record list:** resolved by 101 public `jsoc_info op=rs_list` metadata queries and pinned as `sources.tsv` (2,941 records, sha256 `9dfcd4a92aea7ff9f009ad88814e1085785f96e30d01ea8cd01c255749521160`). Each record carries T_REC, T_OBS, FSN, EXPTIME, NSPIKES and its SUMS directory.
- **Files:** 2,941 RICE_1 tile-compressed `spikes.fits`, fetched anonymously from `http://jsoc.stanford.edu/SUMxx/Dnnn/S00000/spikes.fits` (302 to jsoc1). They total 98,677,440 bytes, all in one pass with 0 retries. Each file's size and SHA-256 are in `downloads/<id>/fetch_status.tsv`.
- **License:** CC0-1.0. The JSOC Data Policy "JSOC CC0 Notice" waives all rights to "data stored and distributed from JSOC data series names sdo.X, hmi.X, and aia.X". `download.sh` re-fetches it as evidence (sha256 `77844042…`).
- **Row semantics:** documented by the MSSL solar wiki page `AIARespike` (SolarSoft `aia_respike`), which `download.sh` fetches as evidence (sha256 `dd50168e…`).

## Shape and conversion

Each natural record is one AIA 171 Å level-1 exposure. Records are selected as follows:
- the record of each slot on a fixed 2-day grid (anchor 2010-05-01, end 2026-11-30);
- kept only if `WAVE_STR` is 171_THIN, `IMG_TYPE` LIGHT, `LVL_NUM` 1, `QUALITY` 0, 1.99 s ≤ `EXPTIME` ≤ 2.01 s, and dims == `NSPIKES` x 3.

Of the 3,011 slots returned, 70 were dropped at discovery:
- 54 not-2.0 s exposures (2.9 s commissioning frames and AEC flare-mode frames);
- 9 with QUALITY ≠ 0;
- 6 non-LIGHT frames;
- 1 with NSPIKES not matching its dims.

Decoding:
- Each file is an empty primary HDU plus a compressed-image BINTABLE: `ZBITPIX` 32, RICE_1, `BLOCKSIZE` 32, `BYTEPIX` 4, one tile per row, no BZERO/BSCALE.
- DATASUM and CHECKSUM are verified.
- All three rows are Rice-decoded. Row 0 is written as little-endian int32 in FITS storage order: no sort, delta coding, crop or concatenation.
- Rows 1-2 are decoded for validation only.

Each sample holds three ascending runs, one per despike pass. Later passes add 8-neighbours of earlier hits.

## Accepted output

- Pinned records: 2,941; built: 2,941; skipped: 0
- Primary samples: 2,941
- Primary values: 19,063,823
- Primary bytes: 76,255,292
- Minimum sample: 218 values; median: 4,683; maximum: 63,431 values
- NSPIKES quantiles (1/5/25/50/75/95/99%): 327 / 610 / 2,131 / 4,683 / 8,658 / 18,506 / 28,851
- Address domain: [8,199, 16,769,012]
- Samples per year: 2010 = 81 (from 22 July), 2011-2025 = 174-183, 2026 = 165 (to 28 November)
- Records with 3 ascending runs: 2,941 of 2,941
- Aggregate SHA-256 of the samples, in index order: `40d0a42cadc698ca3163981c14630d8ab7845475ae9850773b0cf8fe3e5ed44a`

Strict v2 verdict: **OK**.
- best_bf 2.141, top operation `zl.delta_int`, gap -6.81 %.
- Nearest family: `tr_ood:zenodo_marine_dom_mz_f32` with fdist 0.241, d_bf 0.040, c_top3 0.055 (not a clone).
- No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** I ran `gate.py`: PASS with no warnings.
- **Verify:** I ran `verify.sh`: OK, 2,941 samples, 0 skipped, every year 2010-2026. It re-derives each sample with an independent fits_rdecomp port.
- **Build uses local files only:** build.sh runs a seeded synthetic self-test and build.py. build.py reads only `.data/downloads` and checks each file's SHA-256 against the download receipt. No network calls appear in build or verify.
- **Download log:** clean. Inventory ok, both evidence pages ok, liveness ok, pass 1 fetched 2,941 with 0 pending.
- **Bytes**, checked with stdlib struct on more than 14 samples, including the extremes:
  - Values are unique per sample. x and y lie in [2, 4093]. The top byte is always 0 (24-bit addresses in native int32; the EER u32 family is the precedent).
  - Deltas are dominated by +1, +4096, +4095 and +4097 (particle tracks).
  - Every run-2 and run-3 address is an 8-neighbour of an earlier-run hit (66,649 of 66,649 checked). Run-1 share is 74-84 %.
  - The large records (2016-05, 2017-04, 2026-10) are spatially uniform, with the densest 256² block holding about 1 %. They are particle background, not artifacts.
  - Overlap between consecutive samples is at most 1.6 %, so there are no near-duplicates.
- **Third decode of raw FITS:** the emitted sample equals stored row 0. Row 1 is greater than row 2 in about 100 % of entries (original DN vs replacement), matching the MSSL documentation.
- **Rights:** I read the CC0 notice in the saved evidence; it covers aia.X series. There are no credentials and no personal data.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` returns 0 matches. The vocabulary shows no AIA spikes entry.
  - No AIA spikes entry exists in `datasets/`, `attempts/dataset_status.tsv`, `pipeline/candidates.tsv` or downstream `le-u32`.
  - `novelty.py --url` crashes with a tool bug ("Invalid IPv6 URL" in corpus URL normalisation), so I grepped the manifests for the JSOC host and paths: only the HMI series and the AIA synoptic product appear.
  - Labelled `new_content_same_modality` because EER event-address lists exist.
- **Not repair blockers:**
  - About 61 % of the T_REC values fall at 23:59:59 of the day before the grid date, so "00:00 UTC" in the README is approximate to one second.
  - The 2-day grid could have been daily, but 76 MB already meets the per-family need.
