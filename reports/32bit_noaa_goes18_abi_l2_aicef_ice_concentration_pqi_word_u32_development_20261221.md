# GOES-18 ABI L2 AICEF product quality indicator uint32 development

## Outcome

Accepted `noaa_goes18_abi_l2_aicef_ice_concentration_pqi_word_u32`. It holds the per-pixel product quality indicator (`PQI`) bit-field words of the operational GOES-18 (GOES-West) ABI Level-2 Cryosphere Ice Concentration and Extent full-disk product (`ABI-L2-AICEF`), emitted unchanged as native little-endian uint32.

The family sits in the satellite QA bit-field raster modality, which the corpus already has at 32 bits: `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` and `mast_jwst_nircam_sw_rate_dq_flag_word_u32`. Here the instrument, the retrieval and the bit layout are all new. Novelty kind: `new_content_same_modality`. Strict v2 measured it OK. The nearest family is the OLCI LQSF flag word at fdist 0.328, with d_bf 0.74 and c_top3 0.74. There were no redundant series, sibling clones, fill warnings or interleave warnings.

The NOAA GOES NODD buckets already feed the corpus through other products: ACHA cloud-top height u16, CMI C13 u16, GLM u16 and ABI flood u8. This recipe reads a different product file (AICEF) and a different variable.

## Source and rights

- Source: NOAA Open Data Dissemination bucket `noaa-goes18` (anonymous HTTPS), `ABI-L2-AICEF/2025/{DDD}/18/OR_ABI-L2-AICEF-M6_G18_s…_e…_c….nc`.
- Scope: calendar 2025, DOY 001, 046, 091, 136, 181, 226, 271 and 316, the first Mode-6 scan of hour 18 UTC on each (all start 18:00:2x).
- Download: 8 whole files, 50,954,441 bytes. Each is pinned by key, size and single-part MD5 ETag in `scripts/inventory.tsv`. The inventory's SHA-256 is pinned: `62040bdc3b773d5dc5b4b4976d6c58bb39aea1e2b4f494a5116dec240e6456cf`.
- Identity enforced per file:
  - G18, FM3, GOES-West, Full Disk, ABI Mode 6, 2.0 km;
  - NSOF / OE / Realtime;
  - `OR_ABI-L2-ALG-AICE_v02r00.zip` / `v02r00`.
- License: the AWS Registry of Open Data entry `noaa-goes.yaml` lists `arn:aws:s3:::noaa-goes18`. It states "NOAA data disseminated through NODD are open to the public and can be used as desired … NOAA requests attribution". GOES-R products are U.S. Government works.
- Caveat (disclosed): the in-file legacy `license` attribute reads "Access is restricted to approved users only". The accepted ACHA, MPC CMI C13 and GLM GOES recipes treat it the same way.
- Safety: no credentials, no personal data.

## Shape and conversion

Each natural record is one full-disk AICEF product. Its `PQI` variable is a 5424 × 5424 HDF5 little-endian uint32 dataset, stored in 226 × 226 chunks with shuffle (element size 4) then deflate (level 4). 524 of the 576 chunk slots are allocated.

Decoding uses the committed pure-stdlib reader `datasets/noaa_goes16_glm_lcfa_event_energy_u16/scripts/h5lite.py`, imported rather than copied. For each chunk the recipe inflates, un-shuffles and places the chunk at its B-tree offset. Unallocated slots are filled with the Fill Value message's 0, which equals `_FillValue`. The words are written unchanged in C order (y, x): no bit extraction, no remap, no narrowing.

Both build and verify treat these checks as fatal:
- datatype, filters, chunk geometry and fill message;
- the exact 37-name `flag_meanings` string;
- absence of packing, `valid_range`, `flag_masks` and `flag_values`;
- bits named unused (23 and 25–31) never set;
- the bits 0–1 quality-class counts equal the file's own `number_of_{normal,nonretrievable,bad_data}_pixels`, and `number_of_uncertain_pixels` once the off-earth word is excluded.

Build and verify decode by independent routes:
- links: name index vs creation-order index;
- un-shuffle: slice assignment vs arithmetic;
- values: `array` vs `struct`.

Fill 0 (space corners) and the off-earth word `0x017FFFFE` stay in place. They are a fixed geometric mask: 11.60% and 10.06%, 21.66% together, in every sample. IceConc, Temp, Mask and DQF are not emitted; none of them is a 32-bit quantity, and DQF repeats PQI bits 0–1. The sibling AITAF PQI is excluded.

## Accepted output

- Primary series: `g18_abi_aicef_fd_pqi_word_u32` (uint32, little-endian)
- Samples: 8, each 29,419,776 values (117,679,104 bytes)
- Primary values: 235,358,208
- Primary bytes: 941,432,832
- Distinct words per sample: 268–417
- Top word: always `0x7D00EE`, at 35.3–40.2%
- Min / max: 0 / `0x017FFFFE`; min non-fill `0x2C04F0`–`0x6000E2`
- Normal-class pixels: 0 (DOY 316, matching the file statistic) to 44,462 (DOY 271)
- Aggregate decoded SHA-256: `bf79573577685d86a99ee5e24b569ef7cdf359d8aaa16388a32b5d852ea32a3d`
- Strict v2: OK, best_bf 28.6, gap_pct 3.42, nearest `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` (fdist 0.328)

Sample count is limited by the 1 GB cap at the natural record boundary: 9 full disks would exceed it. A bucket listing shows only `ABI-L2-AICEF` and `ABI-L2-AITAF` under `ABI-L2-AI*`. No CONUS or mesoscale AICE product with smaller records exists.

## Judge checks

- `gate.py` passed with no warnings. I re-ran `verify.sh`: exit 0, all 8 files re-decoded by the independent route, byte-identical to build, aggregate SHA-256 equal to the manifest.
- `build.sh` reads only `.data/downloads`. Its only external import is the committed `h5lite.py`. There is no network code in build or verify, and no credentials anywhere.
- Bytes, inspected with stdlib `array`:
  - Byte 3 is 0/1 only (bit 24, the off-earth word). Byte 2 is mostly 0x7D–0x7E. Bytes 0–1 have 20–25 distinct values each.
  - Values exceed the u16 range, so the width is native and not hollow.
  - Mean row run length is 9.06 px.
- Placement: a coarse 48 × 48 map of the surface-type field shows land upper-right (North America), on the right limb (South America) and at the lower-left limb (Australia/NZ), with ocean elsewhere. This is correct GOES-West orientation. With the exact statistics match, it confirms both chunk placement and the values.
- Cross-sample diversity: against DOY 001, only 52–60% of all pixels and 38–49% of on-earth pixels are identical. The samples are not near-duplicates.
- Rights: I fetched `noaa-goes.yaml` myself and confirmed that the License text covers the `noaa-goes18` bucket.
- Novelty:
  - `novelty.py` crashes on a malformed URL in another recipe, so I ran it through a scratch wrapper.
  - URL and terms: no same-source match.
  - `--type`/`--instrument`/`--archive`: 0/0/0.
  - The vocabulary shows the existing 32-bit QA bit-field families, hence `new_content_same_modality` rather than the card's `new_quantity`.
- Precedent for flag words as primary series: LQSF u32 (12 samples, 955 MB) and JWST DQ u32 are accepted, as are MODIS sur_refl_state u16 and PS1 warp mask u16.
- Disclosed weaknesses I weighed:
  - The polarity of the single-bit flags is unverified; the words are emitted unchanged, so this does not affect the bytes.
  - Bits 5 and 7 are always set in non-fill pixels.
  - The fill and off-earth masks are fixed geometry.
  - Entropy is low (about 22× under zstd -3).
