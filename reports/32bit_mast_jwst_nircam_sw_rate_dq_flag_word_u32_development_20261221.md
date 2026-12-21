# JWST NIRCam SW rate DQ flag word uint32: development report

## Outcome

Accepted `mast_jwst_nircam_sw_rate_dq_flag_word_u32`. It collects the native uint32 per-pixel data-quality (DQ) bitfield of JWST NIRCam short-wave H2RG detectors after calwebb_detector1. Each sample is the complete `DQ` extension of one Level-2a `*_rate.fits` product: a full-frame NRC_IMAGE exposure, one per public program.

How this differs from neighbouring families:
- **JWST uncal ramps u16:** the only other NIRCam family, `mast_jwst_nircam_sw_uncal_ramps_u16`, holds raw up-the-ramp SCI DN from Level-1b uncal files of program 2736. That is a different product level, a different quantity and different files, and program 2736 is not in this selection.
- **PS1 warp mask u16:** `ps1_gpc1_ipp_warp_mask_bitfield_u16` has the same measurement type (astronomical survey pixel-mask bitfield) but comes from a different pipeline, flag table and width.
- **S3 LQSF u32:** `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` is the existing 32-bit packed flag raster. It holds dense land, water and cloud classification words; this family holds sparse detector-defect and cosmic-ray words.

Strict v2 measured **STRONG**: best_bf 53.7 with top operation `zl.sparse_num`, gap_pct +5.17, and nearest family `nd:h1_dxy_r` at fdist 0.458. There are no redundant series, sibling clones or interleave warnings. A fill warning fired on value 0 (mode share 0.917) and is justified below.

Novelty is labelled `new_content_same_modality`. The card's `new_source` overclaims, because packed per-pixel QA bitfield rasters already exist at 16 bits (PS1, MOD09A1 state) and 32 bits (LQSF), and the MAST JWST bucket is already a source.

## Source and rights

- **Source:** `https://stpubdata.s3.amazonaws.com/jwst/public/`, the MAST public bucket on AWS Open Data. It is anonymous and not requester-pays.
- **Pinning:** each of the 48 objects is pinned by S3 `versionId`, ETag, size, byte layout, header-piece SHA-256 and frozen DQ-piece SHA-256 in `sources.tsv`.
- **Discovery:** `discover.sh` uses metadata probes only. It runs a `Mast.Caom.Filtered` query (19,991 NIRCam imaging observations, 558 programs with SW filters, 497 after the ≥300 s cut) and walks programs in a fixed sha256 order.
- **Download:** range reads only: the primary+SCI header, the ERR header, and the DQ header plus data in 4 MiB sub-ranges. Every reply must be HTTP 206 with the exact Content-Range, ETag and version id. 806,971,008 B were transferred; the 4,030,591,680 B of full files are never fetched.
- **License:** the MAST Data Use Policy says "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use." The named exceptions are exclusive-access data, community HLSPs (CC BY 4.0) and DSS/GSC (CC BY-NC-SA 4.0). These JWST mission pipeline products from the anonymous public prefix fall under none of them. `download.sh` re-checks the page at download time and reported `evidence_ok cc0=yes`.

## Shape and conversion

- **Natural record:** one SW detector exposure's `DQ` HDU, 2048×2048 = 4,194,304 words, emitted whole in FITS order (row-major, column fastest), little-endian.
- **Source encoding:** FITS `BITPIX=32`, `BZERO=2147483648`, `BSCALE=1`, no BLANK. This is the standard FITS unsigned-32 convention; JWST datamodels declare DQ as uint32.
- **Decode:** pure stdlib. The HDU chain PRIMARY→SCI→ERR→DQ is walked from the cards and the offsets are checked against the pins; the DQ header is at 33,589,440 or 33,592,320. Each big-endian int32 is XORed with 0x80000000 and written as `<u4`. There is no masking, remapping or cropping.
- **Header regime (enforced in download, build and verify):** EXP_TYPE=NRC_IMAGE, CHANNEL=SHORT, SUBARRAY=FULL, a direct-imaging pupil, no coronagraph mask, and FILENAME equal to the object name.
- **Content rules:**
  - zero share ≤ 0.92
  - ≥ 8 distinct words
  - bit 31 set on exactly the 32,704 pixels of the 4-pixel border
  - ≥ 1 JUMP_DET pixel
  - no duplicate samples
- **Selection cut:** discovery also required a 16-row stripe to have ≤ 91.5% zeros. This rejected 198 cleaner, mostly static-mask exposures. It is documented and deterministic, and it biases the set toward cosmic-ray-richer exposures.

## Accepted output

- **Series:** `nircam_sw_full_rate_dq_flag_word_u32`, uint32, little-endian, native_numeric, primary.
- **Samples:** 48, each 16,777,216 B.
- **Totals:** 201,326,592 values, 805,306,368 B. The aggregate sample SHA-256 is `6c07b6f7def0064048189fd912ecee88a758a201a7307aad448e667048fa3f2e`.
- **Coverage:**
  - 48 distinct programs
  - detectors NRCA1 6, NRCA2 5, NRCA3 5, NRCA4 6, NRCB1 8, NRCB2 6, NRCB3 6, NRCB4 6
  - filters F200W 12, F090W 11, F115W 9, F150W 6, F150W2 4, F140M 3, F070W 2, F187N 1
  - readout MEDIUM8 22, DEEP8 15, other patterns 11
  - EFFEXPTM 558.3–9448.4 s (median 1374.3 s)
  - DATE-OBS 2022-02-05 to 2026-10-09
- **Pipeline:** CAL_VER 3.0.0 / jwst_1584.pmap for 45 samples, 1.10.1 / jwst_1110.pmap for 2, 1.9.6 / jwst_1080.pmap for 1.
- **Values:**
  - Zero (good-pixel) share is 0.3635–0.9174, median 0.8640; 33 of 48 samples are ≥ 0.80.
  - JUMP_DET share is 5.9–62.7%.
  - Distinct words per sample: 22–166 (422 across the set). Maximum word: 0x80788001.
  - The border word 0x80380001 covers 0.78% of pixels.
  - Interior words ≥ 65536 are 0.04–0.42% of interior pixels.
  - Bits in use: 0, 1, 2, 10, 11, 12, 14, 15, 16, 19–22, 24, 31.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself: 48/48 ok in 15.8 s. Verify uses its own card parser and a big-int XOR decode, byte-compares every sample, and recomputes the index statistics, scope and manifest totals.
- **Independent decode:** in `/tmp`, using only `struct`, I wrote a decoder with its own header-block scan, `'>i'` and the 2^31 offset. It matched samples 0, 13, 29 and 47 byte for byte against the stored `'<I'` files.
- **Bytes (all 48 samples):**
  - The dominant words are 0, 4 (JUMP_DET) and 0x80380001 (the reference-pixel border).
  - The static flags are rare and include the upper bits 16–24 and 31.
  - Horizontal neighbour equality is 0.74–0.93.
- **JUMP_DET morphology:** in sample 13's central 512×512 block there are 20,675 JUMP pixels in 2,898 components. The dominant sizes are 1, 5 (crosses), 8 and 12, and the largest is 253. This is consistent with the jump step's neighbour expansion and snowballs, so the map is real pipeline output, not an artifact.
- **Repetition:** across 28 NRCB1 pairs and 10 NRCA2 pairs, the static-bit part (about 1.1–1.5% of pixels) is 54–100% identical where reference masks are shared. Only 7.4–30.4% of flagged pixels are identical overall, so no two samples are near-duplicates.
- **Homogeneity:** one instrument channel, one product level, full frame only, one bit table. The three older-pipeline samples differ only in reference-mask content (no bit 24), and this is disclosed.
- **Fill warning:** justified. Zero is the native "no flag set" word, not a missing-data sentinel. It is capped at 0.92 per sample and falls with exposure time as cosmic rays accumulate.
- **Flag word as primary:** this is a judgment call, given that protocol rule 5 lists masks as auxiliary when they ride alongside another primary. Here the DQ extension is the pipeline's separately published, machine-facing per-pixel quality product, and nothing else is emitted. It is native uint32, not widened. The PS1 warp-mask u16 (same measurement type) and S3 LQSF u32 acceptances are direct precedent, and Strict v2 confirms a distinct regime.
- **Rights:** I read the evidence HTML captured at download time and confirmed the CC0 sentence and the exceptions list. A grep found no credentials, signatures or keys in any script.
- **Novelty:** `--terms`, `--type/--instrument/--archive` and `--vocabulary`. `--url` crashes on the known IPv6 parse bug in the tool. There is no prior DQ or rate product locally or downstream.
- **Documentation note, not blocking:** the builder summary's "31–146 distinct words per sample" is a probe-era figure; the realized range is 22–166. The figure does not appear in the README or manifest.
