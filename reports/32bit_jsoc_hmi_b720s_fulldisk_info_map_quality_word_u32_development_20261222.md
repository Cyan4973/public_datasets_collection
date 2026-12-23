# SDO/HMI full-disk vector-inversion quality bit word (hmi.B_720s info_map) uint32 development

## Outcome

`jsoc_hmi_b720s_fulldisk_info_map_quality_word_u32` is accepted with no repair cycles. It holds one primary series, `info_map_word_u32`: the native per-pixel packed quality word of the SDO/HMI full-disk vector-field pipeline from the definitive JSOC series `hmi.B_720s`.
- The VFISV Milne-Eddington inversion writes the upper bits.
- The 180-degree azimuth disambiguation (disambig_v3) writes bits 0-2.

Related recipes:
- `jsoc_hmi_b720s_fulldisk_disambig_confid_codes_u8` (accepted, 8-bit) collects the `confid_map` segment of the 1 Jan / 1 Jul records of the same series.
  - confid_map is an exact function of the info_map top byte: H(confid|info) = 0.
  - info_map carries 0.64 bit/px more: which weak-signal flags fired, and the disambiguation class.
  - The segment files differ, the records are disjoint (1 Apr / 1 Oct here) and the widths differ.
  - The novelty is therefore labelled `new_content_same_modality`, not a new quantity.
- `nasa_heliocloud_sdo_hmi_vector_br_i32`: same parent series, but the HelioCloud re-gridded Br field values, a different quantity.
- `jsoc_hmi_sharp_patch_masks_u8`: a different series (`hmi.sharp_720s`) and a different segment (conf_disambig).

## Source and rights

- **Source:** Stanford JSOC DRMS series `hmi.B_720s`, segment `info_map` ("Updated quality map", int, 4096x4096).
  - One public `jsoc_info op=rs_list` query per download resolves the current SUMS directory of each pinned record and re-confirms the QUALITY, processing DATE and version keywords.
  - Files are fetched anonymously from `http://jsoc.stanford.edu/SUMxx/Dnnn/S00000/info_map.fits` (302 to jsoc1), resumably, with no export requests.
- **Records:** 14 records at 00:00:00 TAI on 1 Apr / 1 Oct, 2020-04-01 .. 2026-10-01. Day 1 qualified in every month.
  - All have QUALITY 0x00000000.
  - All share one regime: INVCODEV `vfisvcombine FD10 2013 Apr. 30; uses time-dependent HMI filter phase maps`, CODEVER5 `disambig_v3.c,v 1.18 2015/04/23`, AMBCODEV `disambig_v3 2013 Dec 06`, AMBGMTRY 2, AMBNEROD 1.
  - 2025-04-01 was reprocessed on 2026-11-02 with the same keywords. Its DATE is pinned.
- **Pins:** `sources.tsv` (sha256 `60397e1a…`) pins, per file, the size, FITS DATASUM and CHECKSUM, plus the disk geometry (CRPIX1/2, CDELT1, RSUN_OBS).
- **Download:** 648,636,480 bytes of RICE_1 tile-compressed FITS, 46.1-46.5 MB per file.
- **License:** CC0-1.0. The JSOC CC0 Notice (`JSOC_Data_Policy.html`, archived under downloads/<id>/evidence/) waives all copyright and related rights to "data stored and distributed from JSOC data series names sdo.X, hmi.X, and aia.X".
  - Requested credit: "Courtesy of NASA/SDO and the AIA and HMI science teams".
  - Citation: Hoeksema et al. 2014, Sol. Phys. 289, 3483.

## Shape and conversion

- **Natural record:** the `info_map.fits` segment file of one 720 s record. That is a whole 4096x4096 CCD image, emitted in FITS storage order with no tiling, cropping or remapping.
- **Decode steps:**
  1. Read an empty primary HDU, then a compressed-image BINTABLE: ZBITPIX 32, RICE_1, BLOCKSIZE 32, BYTEPIX 4, one tile per row, BLANK INT_MIN, no BZERO/BSCALE.
  2. Check DATASUM and the HDU CHECKSUM, both against the file and against the pins.
  3. Rice-decode each row tile with the CFITSIO `fits_rdecomp` 32-bit algorithm.
  4. Reinterpret the int32 words as uint32 bit for bit, and write them little-endian.
- **Bit definitions** (JSOC sharp.htm INFO_MAP, read by the judge in the archived evidence):

  | mask | meaning |
  |---|---|
  | 0x80000000 | missing data |
  | 0x40000000 | low \|B_los\| (< 6.2 G) |
  | 0x20000000 | low V |
  | 0x10000000 | low Q/U |
  | 0x08000000 | bad pixel |
  | 0x0N000000 | convergence index |
  | bits 0-2 | disambiguation class: 0 none, 1 weak not annealed, 3 weak annealed, 7 strong annealed |

- **Missing values:**
  - BLANK INT_MIN is the documented "missing data" word 0x80000000 and is kept.
  - It must be exactly the off-limb pixels: no non-missing pixel beyond R+1 px, valid/πR² within 0.998-1.002, corners missing.
  - Undocumented bits, odd disambiguation classes, and bit 31 combined with other bits are fatal. The exception is limb-tagged 0x80000000|{1,3,7} words in the R-4..R+1 ring, at most 1000 per image. 2021-10-01 has 19 such words, all 0x80000001.

## Accepted output

- **Series:** `info_map_word_u32` (uint32, little-endian, `native_numeric`, primary)
- **Samples:** 14 × 16,777,216 values (67,108,864 bytes each)
- **Primary values / bytes:** 234,881,024 / 939,524,096
- **Per image:**
  - 33-40 distinct words
  - modal word 0x80000000 (off-limb) at a share of 0.320-0.323
  - valid/πR² = 0.99999-1.000004
- **Pooled bit shares:**

  | bit | share |
  |---|---|
  | 0 | 0.6719 |
  | 1 | 0.0481 |
  | 2 | 0.0079 |
  | 25 | 3e-6 |
  | 27 | 3 px in total |
  | 28 | 0.2272 |
  | 29 | 0.0197 |
  | 30 | 0.4623 |
  | 31 | 0.3215 |

- **Solar-cycle signal:** bits 1/2 (annealed classes) rise from 0.27 M / 13 k px (2020-04) to 1.34 M / 258 k px (2024-10).
- **Strict v2: STRONG**
  - best_bf 14.458, top op `zl.tokenize_numeric_sorted`, production gap -4.01%, mode share 0.332
  - nearest neighbour `mpc_gnatsgo_nccpi3all_crop_productivity_f32` at fdist 0.651 (d_bf 0.99)
  - the 32-bit flag-word families are at fdist 0.93 (OLCI LQSF), 0.99 (GOES PQI), 1.31 (JWST DQ) and 1.36 (SPHEREx)
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py staging/<id>` PASS with no warnings (234,881,024 values, 939,524,096 bytes, 14 samples, width 32).
- **verify.sh:** run by the judge, exit 0 in about 17 s, with `verify ok series=info_map_word_u32 samples=14 bytes=939524096`.
  - verify.py has an independent header walker, checksum and byte-wise Rice decoder, and does not import the build modules.
- **Independent decode:** my own MSB-first integer-bit-reader Rice decoder, written from scratch in /tmp, decoded 114 rows (every 37th row plus 2047-2049) of each of 20200401, 20211001, 20250401 and 20261001.
  - All 456 rows match the emitted samples exactly, and each tile is consumed to its exact byte length.
  - The headers confirm ZBITPIX 32, RICE_1, ZTILE 4096x1, BYTEPIX 4, BLANK INT_MIN, no BZERO/BSCALE.
- **Byte regime** (20200401 / 20241001):
  - 34 / 37 distinct words; H = 2.38 / 2.68 bit/px.
  - The top byte holds 7-8 values, bytes 1-2 are always 0, and byte 0 is in {0,1,3,7}.
  - These are native int32 positions, not widened small codes.
- **Duplication and structure:**
  - Same-pixel agreement across epochs on disk is 0.263 against 0.256 under independence, so there are no near-duplicates.
  - Horizontal neighbour agreement is 0.425 against 0.300 under independence.
  - The low bits are spatially coherent: P(bit1 | left set) = 0.955 against a base of 0.118, and for bit 2, 0.840 against 0.023. So they are not the pseudo-random flip bit that was dropped from the confid recipe.
  - H(low3 | top byte) = 0.58 bit/px, so the disambiguation class adds information beyond confid_map.
- **Index:** 20211001 records max 0x80000001, with 19 limb-tagged words at dr -2.68..-0.89 px, as the README documents.
- **Reproducibility:**
  - build.sh and its scripts use only stdlib and local files; they make no network calls.
  - download.latest.log shows 14/14 paths resolved from a fresh jsoc_info query and all files validated (648,636,480 bytes, matching the pin).
  - No credentials appear in any script. discover.py, which runs at author time only, uses curl.
- **Rights:** I read the archived CC0 notice text myself. It covers hmi.X series, which include hmi.B_720s.
- **Novelty:**
  - `--terms` matches only the two related HMI recipes. There are no downstream or registry matches for info_map.
  - `--type/--instrument/--archive` gives 0/0/1 (the confid recipe).
  - `--url` crashes on the known bracketed-URL IPv6 bug in the tool.
  - `--vocabulary` shows existing 32-bit pixel QA bitfield families, hence `new_content_same_modality`.
- **Flag word as primary:** this follows the JWST DQ, OLCI LQSF, SPHEREx and GOES PQI precedents. The word is the pipeline's separately published per-pixel quality product, nothing else is emitted, and it is kept at its native width.
- **Not blocking:**
  - The scout card's title gives the epoch window 2016-10..2022-04 and "bits 20-26". The recipe realized 2020-04..2026-10 and reads the convergence index as the 0x0N000000 nibble, where the data put it. The manifest and README are consistent with the realized output.
  - Output is 939.5 MB, close to the 1 GB cap. It is bounded by 14 whole natural records, comparable to the accepted HMI Br i32 recipe.
