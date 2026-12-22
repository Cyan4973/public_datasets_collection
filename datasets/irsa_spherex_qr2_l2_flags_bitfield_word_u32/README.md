# irsa_spherex_qr2_l2_flags_bitfield_word_u32

Per-pixel pipeline flag words from NASA's SPHEREx all-sky spectral survey.
Each sample is the whole FLAGS extension of one Level-2 spectral-image file from
detector 1 (SWIR band 1): 2040 × 2040 bit-field words. FITS stores them as
big-endian int32 (BITPIX 32, no scaling); every word is non-negative and below
2^22, and the recipe writes them as little-endian uint32. That is 4,161,600
values, or 16,646,400 bytes, per exposure.

## What the words mean

The SSDC Level-2 pipeline (QR2 run `l2b-v20`, `VERSION = 6.4+psffix1`) sets one
bit per condition. The `MP_*` cards in every FLAGS header define the bits, and
the recipe pins that block byte-for-byte:

| bit | flag | meaning |
|---|---|---|
| 0 | TRANSIENT | transient detected during sample-up-the-ramp |
| 1 | OVERFLOW | overflow during SUR |
| 2 | SUR_ERROR | error in onboard processing |
| 4 / 5 | PHANTOM / REFERENCE | phantom / reference pixel |
| 6 | NONFUNC | permanently unusable |
| 7 | DICHROIC | low efficiency due to dichroic |
| 9 | MISSING_DATA | onboard data lost |
| 10 / 11 | HOT / COLD | hot pixel / anomalously low signal |
| 12 | FULLSAMPLE | full sample history available |
| 14 | PHANMISS | phantom correction not applied |
| 15 | NONLINEAR | nonlinearity correction unreliable |
| 17 | PERSIST | persistent charge above threshold |
| 19 | OUTLIER | flagged by Detect Outliers |
| 21 | SOURCE | pixel mapped to a known (catalog) source |

A word is the OR of its flags, for example `0x200005` = SOURCE | SUR_ERROR | TRANSIENT.
`0` is the native "no flag" word, not fill.

What the probes found (10 real FLAGS images decoded at authoring time):
- 50–60 distinct words per image.
- The SOURCE bit is set in 25–93% of pixels, depending on the field.
- OUTLIER covers about 0.3–2.5% of pixels; TRANSIENT and SUR_ERROR about 0.5–1.5%.
- PERSIST, COLD, NONFUNC (a fixed 1,898-pixel map), FULLSAMPLE and OVERFLOW
  are rarer, but present in every image.

**Honest framing:** SOURCE dominates the nonzero pixels. It comes from the
pipeline's projection of a source catalog onto the exposure, not from the
detector itself. The family is the pipeline's separately published per-pixel
quality product, as in the accepted JWST NIRCam DQ precedent
(`mast_jwst_nircam_sw_rate_dq_flag_word_u32`). It is not a physical measurement.
The rest of each word (OUTLIER, TRANSIENT, SUR_ERROR, PERSIST, etc.) is
detector-driven and differs per exposure.

## Source

- IRSA SPHEREx bucket on AWS Open Data:
  `https://nasa-irsa-spherex.s3.us-east-1.amazonaws.com/qr2/level2/`.
  Access is anonymous HTTPS, and the bucket is not requester-pays.
- Quick Release 2 has 129 week groups, `2025W17_4B` … `2026W29_2A`.
- Layout: `<group>/<run>/<detector>/level2_<group>_<obs>_<exp>D<det>_spx_<run>.fits`.
  A group can split its detectors across two or three runs, e.g. detector 1 in
  `l2b-v20-2025-241` and detectors 2–6 in `l2b-v20-2025-240`.
- Files are 71.6 MB, uncompressed. The HDUs are PRIMARY (empty), IMAGE
  (float32), FLAGS (int32), VARIANCE, ZODI, PSF and WCS-WAVE.

## What is downloaded

`download.sh` never fetches whole files. Each selected object gets two HTTP
Range GETs, both carrying `If-Match: "<pinned ETag>"`:
1. `bytes=0-23039`: the PRIMARY and IMAGE headers, used for the exposure-regime
   checks and to locate FLAGS.
2. `bytes=16669440-33330239`: the complete FLAGS HDU, i.e. its 14,400-byte
   header and the 16,646,400-byte data unit.

The offsets are parsed from the headers at discovery and pinned in `sources.tsv`.
They are 23,040 and 14,400 header bytes for all 170 candidates. The IMAGE,
VARIANCE, ZODI, PSF and WCS-WAVE data units are never fetched. A reprocessed
object answers HTTP 412. Interrupted transfers resume by re-requesting the
missing tail.

The 34 rank-0 files total 567,250,560 bytes. Each content-rule fallback (below)
adds 16,683,840 bytes transferred, and the rejected file is deleted. Realized
on 2026-12-22: 19 fallbacks, so 53 FLAGS HDUs (~0.88 GB) were transferred and
567.4 MB remained on disk after the rejected ones were deleted.

## Selection (`discover.sh` → `scripts/discover.py` → `sources.tsv`)

1. Keep the 2025 week groups whose runs are all `l2b-v20`: 67 groups.
   - 2025W51–W52 use `l2b-v21`/`l2b-v22` and are excluded.
   - 2026 groups overlap QR3 and are excluded.
2. Keep the lexicographically first group of each ISO week: 34 groups,
   `2025W17_4B` … `2025W50_1A`.
3. In each group, pool the detector-1 objects of all its `l2b-v20` runs. Listings
   are paginated and hold 1,573–1,867 exposures per group. No exposure appears
   in two runs (asserted).
4. Sort the observation numbers. Take five ranked candidates at positions
   ⌊f·n⌋, f = 1/2, 1/4, 3/4, 1/8, 7/8, preferring exposure 1 of the observation.
   These positions are far apart in time, so they fall on different parts of
   the sky. A candidate that fails the header regime moves on to the next
   unused observation. On 2026-12-22 none failed.
5. Discovery range-probes only headers: at most 115,200 bytes of PRIMARY+IMAGE
   header and 57,600 bytes of FLAGS header per candidate. It pins key, ETag,
   size, Last-Modified, offsets, the SHA-256 of both header byte ranges, OBSID,
   EXPIDN, DATE-OBS, pointing, galactic l/b and XPOSURE.

### Content rule (deterministic fallback)

`download.sh` keeps the lowest rank whose FLAGS image has a **modal-word share
below 0.80**. A valid file that fails this is logged in `rejected.tsv`,
deleted, and replaced by the next rank. All 5 ranks failing is fatal.
- Files fail at both tails. Dense galactic-plane fields fail where the
  catalog SOURCE bit covers more than 80% of pixels (2025W37_1A rank 0 at
  b = 0.0°: modal 0x200000 at 80.3%). Sparse high-latitude fields fail where
  more than 80% of pixels carry no flag at all (modal word 0).
- Realized on 2026-12-22: 19 candidates rejected across 15 of the 34 groups.
  12 rejections were sparse (modal 0, zero share 0.805–0.835) and 7 were dense
  (modal 0x200000, share 0.803–0.975). Kept ranks: 21 × rank 0, 9 × rank 1,
  2 × rank 2, 2 × rank 3. Kept modal shares run from 0.524 to 0.780. The
  realized sample therefore under-represents both the emptiest and the most
  crowded skies; it is a mid-density slice of the survey.
- The rule keeps every sample away from a single-value-dominated image, which
  is the gate's 80% fill-warning line. The OLCI LQSF recipe uses the same kind
  of rule, at ≤ 0.70.
- The rule biases the selection away from both extremes. Plane
  fields still enter when they pass (e.g. 2025W37_1A rank 1 at b = 6.7°,
  modal share 0.717).
- `rejected.tsv` and `filtered/<id>/ingest_stats.json` record every rejection.
  build and verify re-check that each kept file is the lowest non-rejected rank.

### Why 34 samples

- One natural record is 16.6 MB, so 34 records come to 566 MB. That is well
  above the ~100 MB per family that downstream sub-samples, and under the 1 GB
  cap.
- Taking all 67 eligible groups would exceed the cap. One per ISO week covers
  the whole 2025 v20 period, from late April to mid-December 2025.

## Homogeneity

Every sample meets all of the following; download, build and verify check them.
- **One detector:** directory `1/`, `D1` in the file name, IMAGE `DETECTOR = 1`.
- **One release and pipeline:** QR2 `l2b-v20` runs, PRIMARY `VERSION = '6.4+psffix1'`.
- **One bit definition:** the 18-card `BUNIT` / `EXTTYPE = 'MASK'` / `MP_*`
  block is byte-identical to the pinned one, and the same 11 `N_<flag>` count
  cards are present.
- **One encoding:** FLAGS `BITPIX = 32`, 2040 × 2040, `PCOUNT = 0`,
  `GCOUNT = 1`, with no BZERO, BSCALE, BLANK or ZIMAGE. QR3 FLAGS are
  RICE-compressed and are not mixed in.
- **One observing mode:** all-sky survey exposures (`NON_SURVEY = False`,
  `XPOSURE` ≈ 113.6 s) that passed both the L1 and L2 DQA, with `DETCOORD = sky`.

## Conversion and validation

- **Conversion:**
  1. Walk the PRIMARY and IMAGE headers to END.
  2. Skip the 16,646,400-byte IMAGE data unit, which is not downloaded.
  3. Walk the FLAGS header to END.
  4. Byte-swap the 16,646,400 data bytes from big-endian int32 and write
     little-endian uint32, column fastest then row, to
     `samples/<id>/spherex_qr2_d1_l2_flags_word_u32/<stem>.u32`.

  No bit is split out, remapped or masked, and there is no cropping.
- **Semantic checks:** a file that fails any of these is fatal, not skipped:
  - every word satisfies 0 ≤ w < 2^22
  - no bit is set outside the 16 `MP_*` definitions
  - for each of the 11 `N_<flag>` header counts, the number of pixels with
    that bit set equals the count exactly (all probes matched to the pixel)
  - at least 8 distinct words, not all zero, no duplicate image
  - all ETag, size and SHA-256 pins hold
- **Verification:** `verify.sh` uses its own regex card parser and byte-swaps
  by slice interleaving, where build uses `array.byteswap`. It byte-compares
  every sample and recomputes word statistics and bit counts from the stored
  uint32. It then re-checks:
  - the `N_<flag>` counts and the `MP_*` bit map
  - the rank and content-rule selection
  - one sample in each of the 34 week groups
  - the manifest's `sample_count` and `total_size_bytes`
- **Self-test:** `scripts/selftest.py` runs from `build.sh`. It builds a
  synthetic SPHEREx-shaped FLAGS HDU and confirms that both walkers and both
  decoders agree with a `struct` reference. It also confirms that a wrong
  `N_OUTLIER`, an undefined bit, a word ≥ 2^22, a negative word, an altered
  `MP_SOURCE` card and an 85% single-word image are each rejected.

## Novelty and breadth

- `novelty.py --terms spherex "flag word"`: the only SPHEREx recipe is
  `irsa_spherex_qr3_l2_spectral_image_f32`. It takes float32 IMAGE data from
  different files (QR3, `l2b-v27`, 2026 groups) and never fetches FLAGS, so no
  source file is reused.
- 32-bit flag-word families already exist: JWST NIRCam DQ, Sentinel-3 OLCI
  LQSF and GOES-18 ABI AICEF PQI. This recipe is therefore
  **new content in a known modality** (`new_content_same_modality`).
- An early Strict v2 run (`zlsim.py gate`) on 4 probe images (W18, W30, W42,
  W50) gave verdict **STRONG**:
  - nearest family `coco_panoptic_segment_id_u32` at fdist 0.648
  - OLCI LQSF at fdist 0.704, GOES PQI at 0.754; JWST NIRCam DQ was not among
    the nearest 8
  - production gap −10.2%, best depth-3 ratio about 38×
  - no clone conditions met

## License

NASA's Science Data Licenses page
(<https://science.data.nasa.gov/about/license>) says: "Unless the data file
is marked with a restrictive notice or license, data that is provided from a
NASA-led mission including observations, engineering, calibration, and
auxiliary data are licensed as Creative Commons Zero. There are no
restrictions on the usage of these data."
- SPHEREx is a NASA MIDEX mission run by JPL and Caltech.
- The pinned headers carry no license or restrictive notice.
- IRSA asks for the acknowledgement quoted in `manifest.toml`.
- `download.sh` saves both pages as evidence. A transport failure only logs a
  warning; a fetched page that has lost the quoted text is fatal.

## Caveats

- QR products are preliminary calibrations, and IRSA has re-issued QRs in
  place. A reprocessed object changes ETag and the download fails with HTTP
  412. Re-run `discover.sh` and rebuild in that case.
- Flag words have low entropy (order-0 about 1.0–1.2 bits per pixel for images that pass the
  content rule, lower for the rejected fields), and spatial
  structure follows the source footprints. That is the nature of a mask
  product; the Strict v2 probe still places it far from existing families.

## Files

- `discover.sh`, `scripts/discover.py`: resolve `sources.tsv` (metadata-only probes)
- `download.sh`, `scripts/check_payload.py`: range fetch, validation, content rule
- `build.sh`, `scripts/build.py`, `scripts/spherex_flags.py`, `scripts/selftest.py`
- `verify.sh`, `scripts/verify.py`
