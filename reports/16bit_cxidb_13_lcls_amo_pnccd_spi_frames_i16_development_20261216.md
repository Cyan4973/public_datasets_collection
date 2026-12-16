# CXIDB ID 13 LCLS AMO back-pnCCD single-shot diffraction frames int16 development

## Outcome

Accepted `cxidb_13_lcls_amo_pnccd_spi_frames_i16`. The recipe produces single-shot X-ray free-electron-laser diffraction frames of aerosolised T4 bacteriophage. They were recorded on the back (small-angle, 777 mm) pnCCD of the CAMP end-station at the LCLS AMO beamline, in experiment amo15010 (18–20 June 2010, 1.0 nm). Pixels are the native dark-subtracted signed int16 ADU stored in CXIDB entry 13's per-event CXI (HDF5) files.

This is the corpus's first CXIDB, pnCCD and XFEL single-particle family. The nearest local families are:
- crystalline Bragg-spot frames: `irrmc_aps19id_adsc_q315_diffraction_frames_u16`, `empiar_10318_microed_diffraction_frames_u16`;
- neutron SANS count frames: `ncnr_ng7sans_ornl_detector_counts_i16`;
- XFEL ring profiles: `dataverse_lcls_silver_cxs_q111_ring_intensity_f64`.

Strict v2 measured it STRONG. Its nearest family is `tr_ood:rousettus_vocalization_pcm_i16`, with fdist 0.421, d_bf 0.218, c_top3 0.235, best_bf 3.895 and gap −1.97%.

## Source and rights

- Source: CXIDB entry 13, https://cxidb.org/id-13.html. Dataset doi:10.11577/1096915; Kassemeyer et al., Opt. Express 20, 4149 (2012).
- Licence: CC0. The entry page says "Licensed under the CC0 Public Domain Dedication Waiver." Its JSON-LD carries `"license" : "http://creativecommons.org/about/cc0"`.
- The page links all 59 run tars, including the 23 pinned here.
- download.sh and build.sh re-check the CC0 sentence, the JSON-LD licence and every pinned tar link.
- Access: anonymous HTTPS byte ranges from cxidb.org. Only a bounded prefix of each tar is fetched, ending exactly at the end of the 3rd member. That is 4.10–4.57 MB per tar, 100,217,349 B in total, with length and SHA-256 pinned in `scripts/sources.tsv`.

## Shape and conversion

- **Records.** One natural record is one FEL shot, which is one per-event CXI file. A sample is `/entry_1/instrument_1/detector_3/data` ('back pnCCD top half', 512x1024) followed by `detector_4/data` ('back pnCCD bottom half', 512x1024). That is 1,048,576 int16 little-endian values, unchanged: no flip, mask, offset or rescale.
- **Decoder.** A pure-stdlib HDF5 subset reader handles superblock v0, symbol-table groups and v1 B-tree type-1 chunk indexing, with 64x128 chunks and deflate only. Anything else is fatal.
- **Scope.** amo15010 runs r0068–r0131, taking the first 3 members in tar order with no hit/miss selection. Excluded:
  - amo10510, a separate beamtime;
  - amo15010 from the 2nd shot of r0133 onward, which stores 511-row halves (geometry cut-over);
  - the front pnCCD, a wide-angle, noise-dominated second regime.
- **Dark offset.** Dark-calibration runs 73, 113 and 127 are used. The 6 frames on dark 127 (r0129, r0131) have a residual mode of −5/−6 ADU instead of 0. Detector, unit, lattice and pipeline are the same.

## Accepted output

- Primary series: `back_pnccd_frame_i16` (int16, little-endian, native_numeric)
- Samples: 69 (23 runs × 3 shots), all distinct
- Values: 72,351,744 (1,048,576 per sample)
- Bytes: 144,703,488 (2,097,152 per sample)
- Value range: −526 to 13,477 ADU
- Order-0 entropy per frame: 3.80–6.06 bits (median 4.14)
- Fraction of pixels with |v| > 20, per frame: min 0.0069, median 0.0286, max 0.186
- Distinct values per frame: 407–8,777; modal fraction 0.08–0.15
- Corner z: 0.777 m in every file; sample name 'T4 bacteriophage' in every file

## Judge checks

- **Gate.** I ran `gate.py` myself: PASS with no warnings.
- **Verify.** `verify.sh` passed: self-test ok; 69 frames re-derived via stdlib tarfile and byte-compared; realized pins and manifest totals match.
- **Locality.** build.sh and verify.sh contain no network calls and read only local prefixes and id-13.html.
- **Decode is exact.** I found what Cheetah's `data_sum` actually is: the sum over the 1024 columns of the int16-wrapped column sums. Recomputed from the emitted sample bytes, it equals the stored `data_sum` exactly in 138 of 138 halves. This independent source checksum shows:
  - every value is decoded exactly;
  - column placement is correct;
  - no pixel is wrapped (the builder had only checked congruence modulo 2^16).
- **Real image content.** I inspected bytes with struct:
  - readout noise is symmetric around 0;
  - ASCII thumbnails show a centred, smooth speckle and diffraction pattern spanning both halves;
  - there are no discontinuities at the 64-row and 128-column chunk edges.
  - The one jump at column 511|512 appears only in saturated rows of the brightest frame. Its checksum still matches, so it is source content.
- **No near-duplicates.** Consecutive shots of the same run share about 9.5% identical pixels, with mean |diff| about 5 ADU.
- **Rights.** I fetched the entry page fresh and confirmed the CC0 sentence, the JSON-LD licence and the tar listing. No credentials appear in any script, and there is no personal data.
- **Novelty.** `novelty.py` with URL and terms (cxidb, pnCCD, T4 bacteriophage, amo15010, Kassemeyer) matched only this candidate. Type, instrument and archive checks returned 0. The registry has no CXIDB, pnCCD or single-particle entries.
- **Breadth.** The driver's Strict v2 result is STRONG, and the redundant, sibling, fill and interleave lists are all empty.
