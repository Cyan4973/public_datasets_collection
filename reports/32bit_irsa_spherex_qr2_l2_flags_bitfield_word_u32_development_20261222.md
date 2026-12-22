# SPHEREx QR2 Level-2 detector-1 FLAGS bit-field word uint32: development report

## Outcome

Accepted `irsa_spherex_qr2_l2_flags_bitfield_word_u32`. Each sample is the complete FLAGS extension of one SPHEREx Quick Release 2 Level-2 spectral-image file from detector 1 (SWIR band 1, 2040×2040 HgCdTe H2RG):
- It holds the per-pixel processing and quality bit-field word written by the SSDC Level-2 pipeline (`l2b-v20`, `VERSION = 6.4+psffix1`).
- Words are kept whole, in native order. FITS stores them as BITPIX 32; the recipe writes little-endian uint32.

How this differs from neighbouring families:
- **SPHEREx QR3 IMAGE f32:** `irsa_spherex_qr3_l2_spectral_image_f32` is the only other SPHEREx family (downstream `spherex_qr3_d1_l2_image_mjysr_f32` is the same material). It holds calibrated float32 surface brightness from QR3 `l2b-v27` files of 2026 week groups and never fetches FLAGS. This recipe uses different files (QR2, 2025 groups) and a different quantity.
- **JWST NIRCam DQ u32:** `mast_jwst_nircam_sw_rate_dq_flag_word_u32` is the existing 32-bit member of the same measurement type (`survey_image_pixel_mask_bitfield`). It holds sparse detector-defect and jump words, about 86% zero. SPHEREx FLAGS is dominated by the catalog-footprint SOURCE bit 0x200000 over 20–78% of pixels, with OUTLIER, TRANSIENT and PERSIST bits on top.
- **OLCI LQSF and GOES PQI u32:** these are 32-bit Earth-observation QA words with a different bit table and generation process.

Strict v2 measured **STRONG**: best_bf 35.0 with top operation `zl.delta_int`, gap_pct −3.8, nearest family `tr_train:coco_panoptic_segment_id_u32` at fdist 0.764 (d_bf 2.08, c_top3 2.21, not a clone). There are no redundant series, sibling clones, fill warnings or interleave warnings; the series mode share is 0.749.

Novelty is labelled `new_content_same_modality`, because per-pixel survey mask bit-fields already exist at 16 and 32 bits.

## Source and rights

- **Source:** the IRSA SPHEREx bucket on AWS Open Data, `https://nasa-irsa-spherex.s3.us-east-1.amazonaws.com/qr2/level2/`. It is anonymous HTTPS and not requester-pays.
- **Pinning:** `sources.tsv` pins 170 candidates (34 week groups × 5 ranks) by key, ETag, object size (71,634,240 B), Last-Modified, offsets (IMAGE data 23,040; FLAGS header 16,669,440, length 14,400) and the SHA-256 of both header ranges. All 170 have the same layout.
- **Download:** two Range GETs per object, each with `If-Match` on the ETag: bytes 0–23,039 for the headers, then the 16,660,800-byte FLAGS HDU. The IMAGE, VARIANCE, ZODI, PSF and WCS-WAVE data units are never fetched. About 0.88 GB was transferred for 53 FLAGS HDUs (34 kept, 19 content-rule fallbacks deleted).
- **License:** the NASA Science Data Licenses page says "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data."
  - SPHEREx is a NASA MIDEX mission (JPL/Caltech).
  - The pinned headers carry no restrictive card.
  - The IRSA acknowledgement is reproduced in the manifest citation.
  - Both pages are captured as evidence at download time.

## Shape and conversion

- **Natural record:** one detector-1 all-sky survey exposure's FLAGS HDU (XPOSURE 113.5826 s): 2040×2040 = 4,161,600 words, emitted whole in FITS order (column fastest, then row).
- **Source encoding:** FITS `BITPIX = 32`, with no BZERO, BSCALE, BLANK or ZIMAGE. All words are non-negative and below 2^22, so the int32 and uint32 bit patterns are identical.
- **Decode:** pure stdlib.
  1. Walk the PRIMARY and IMAGE headers to END.
  2. Skip the 16,646,400-byte IMAGE data unit.
  3. Walk the FLAGS header to END.
  4. Byte-swap the 16,646,400 data bytes from BE int32 to LE uint32.

  There is no masking, remapping, cropping or tiling.
- **Header regime (enforced in download, build and verify):**
  - EXTNAME = FLAGS, EXTTYPE = MASK, 2040×2040
  - the 18-card BUNIT/EXTTYPE/MP_* block byte-identical to the pinned l2b-v20 block
  - the 11 `N_<flag>` count cards present
  - DETECTOR = 1, DETCOORD = sky, NON_SURVEY = False, L1DQAFLG = L2DQAFLG = Pass
  - OBSID equal to the file name
- **Data checks:**
  - every word satisfies 0 ≤ w < 2^22, with no undefined bits
  - the per-bit pixel counts equal all 11 `N_<flag>` header counts exactly
  - ≥ 8 distinct words, not all zero, no duplicates
- **Selection:**
  - Discovery: the first week group of each 2025 ISO week whose runs are all l2b-v20 (34 groups, 2025W17_4B … 2025W50_1A). Five ranked observations per group at positions ⌊f·n⌋, f = 1/2, 1/4, 3/4, 1/8, 7/8.
  - Download: keeps the lowest rank whose FLAGS modal-word share is < 0.80. It rejected 19 candidates: 12 sparse fields (modal word 0, share 0.805–0.835) and 7 dense galactic-plane fields (modal 0x200000, share 0.803–0.975). Kept ranks: 21×0, 9×1, 2×2, 2×3.
  - The README discloses that the result is a mid-density slice of the sky.

## Accepted output

- **Series:** `spherex_qr2_d1_l2_flags_word_u32`, uint32, little-endian, native_numeric, primary.
- **Samples:** 34, each 16,646,400 B (4,161,600 values).
- **Totals:** 141,494,400 values, 565,977,600 B. The aggregate SHA-256 over samples in index order is `2b2c90dff0e8d48708c4e3432bf837ee0e33f3556bd4dbe4a6d50417738fab8f`.
- **Coverage:**
  - 34 week groups, DATE-OBS 2025-04-26 to 2025-12-09
  - 32 dated l2b-v20 runs
  - galactic latitude −58.9° to +49.6° (|b| ≥ 6.7°)
- **Values:**
  - Distinct words per sample: 48–68.
  - Modal word is 0 in 20 samples and 0x200000 in 14; modal share 0.524–0.780; zero share 0.206–0.780.
  - SOURCE covers 19.5–78.3% of pixels and OUTLIER 0.87–2.94%. NONFUNC is a fixed 1,898 pixels in every sample.
  - Max words are 0x220046, 0x220047, 0x220805 and 0x221000. Byte 2 is used in 24–62% of pixels; byte 3 is always 0.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself: verify_ok, 34/34, 8.5 s, modal share 0.5238–0.7797, 19 rejected candidates.
- **Independent decode:** in `/tmp/autocollect/<id>/`, using `struct '>i'` and my own END-block scan, I decoded the downloaded FLAGS HDUs of samples 0, 7, 16, 25 and 33. All matched the stored `'<I'` sample files exactly.
- **Morphology:**
  - An ASCII rendering of a 40×120 block of sample 16 shows hard-edged SOURCE footprint disks of varying radius (catalog projection), isolated OUTLIER and TRANSIENT pixels, small PERSIST clusters and a 30×8 FULLSAMPLE (0x1000) window.
  - SOURCE row-run lengths peak at 3–5 px.
  - Horizontal and vertical neighbour equality are both 0.81–0.89.
- **Repetition:** across all 561 pairs (on every 32nd row), word equality is 0.31–0.63 (median 0.48) and SOURCE Jaccard 0.12–0.61, the latter only between dense fields. The static-flag pixel sets differ per exposure (3,368–5,582 px). No near-duplicates.
- **Width:** native BITPIX 32, not widened. Upper bits 17, 19 and 21 are set in a large share of pixels, so the family is not hollow.
- **Flag word as primary:** this is a judgment call under protocol rule 5. As with the JWST NIRCam DQ precedent, the FLAGS extension is the pipeline's separately published, machine-facing per-pixel quality product, and nothing else is emitted. The JWST DQ u32, OLCI LQSF u32, GOES PQI u32, HST WFC3 DQ u16 and PS1 mask u16 acceptances are direct precedent. The SOURCE bit is catalog-derived, which the README discloses; it is still native upstream content, not a local overlay.
- **Content rule:** deterministic, symmetric, disclosed, and re-checked by build and verify (each kept file is the lowest non-rejected rank). It biases the set away from the emptiest and most crowded skies. That is acceptable, given the OLCI (≤ 0.70) and DEM mask (≤ 0.75) precedents.
- **Rights:** I read the captured license HTML and confirmed the CC0 sentence, and the IRSA page carries the acknowledgement. No license or restrictive card appears in the headers. The only credential-like grep hits are S3 continuation tokens.
- **Novelty:**
  - `--terms`, `--type/--instrument/--archive` and `--vocabulary` were run.
  - `--url` crashes on the known IPv6 parse bug, so I grepped the manifests instead. The QR3 recipe uses `qr3/level2/` only.
  - No QR2 or FLAGS recipe exists locally or downstream.
- **Documentation notes, not blocking:**
  - The manifest's semantic_meaning and the README's probe section quote probe-era figures ("25–71%" SOURCE, "~50–60" distinct words); the realized ranges are 19.5–78.3% and 48–68.
  - The README's early zlsim figures (fdist 0.648, gap −10.2%) were measured on 4 probe images; the driver's measurement on the final 34 samples is fdist 0.764 and gap −3.8%.
