# SOFIA FIFI-LS raw red-channel ramp readouts int16 development

## Outcome

Accepted `irsa_sofia_fifils_raw_red_ramp_readouts_i16`: native signed 16-bit integrating-amplifier ramp readouts of the red (115-203 µm) stressed Ge:Ga photoconductor array of FIFI-LS, the integral-field far-infrared spectrometer on SOFIA.

It is distinct from the only other SOFIA family, `sofia_hawc_plus_raw_sq1_feedback_i32`. That recipe comes from a different instrument tree (HAWC_PLUS) and holds TES bolometer SQUID feedback at 32 bits. It is also distinct from `mast_jwst_nircam_sw_uncal_ramps_u16`, which holds frame-major HgCdTe group images. Here each sample is per-pixel sawtooth streams from a far-IR photoconductor with an integrating amplifier: 32 non-destructive reads, then a reset.

## Source and rights

- **Source:** NASA/IPAC IRSA anonymous tree, https://irsa.ipac.caltech.edu/data/SOFIA/FIFI-LS/
- **Pinned files:** 90 raw `_lw.fits` files listed in `files.tsv` with URL, exact size and sha256. Download: 660,101,760 bytes.
- **Crawl:** 19 cycles, 128 flights, 91,654 `_lw` files.
- **Header sample:** 3,270 headers read by range request. 1,975 qualified after the regime filters (counts documented).
- **Selection:** one median candidate per flight, from all 90 qualifying flights.
- **License:** CC0-1.0, from science.data.nasa.gov/about/license. NASA-led mission data, including observations, are CC0 unless marked with a restrictive notice. The basis is the same as the accepted HAWC+ recipe on the same IRSA SOFIA tree. The header scan for restrictive wording found 0 hits in all 90 files.

## Shape and conversion

Each raw file is a primary HDU plus a `FIFILS_rawdata` BINTABLE: one 952-byte row per readout, HEADER `8I` and DATA `468I` with TDIM (26,18).

- DATA has no TZERO2 or TSCAL2, so it is true big-endian int16.
- The 400 science pixels are kept, as in the SOFIA Redux `fit_ramps.resize_data`: spexel rows 1..16 × spaxel columns 0..24.
- Dropped:
  - row 0: empty-pixel bias reference, nearly constant at about -29,300
  - row 17: unused spexel
  - column 25: chopper and grating housekeeping words
- The values are byte-swapped to little-endian and transposed to pixel-major. Each sample is `[400, 7680]`, one per file. No arithmetic is applied.

Every file is checked for:
- regime keywords (OBJECT, SYMMETRIC_CHOP, 2POINT, RAMPLN_R 32, C_CHOPLN 64, CAP_R 1330, ZBIAS_R 60)
- table layout, and an HDU chain that ends exactly at EOF
- the 32-readout ramp structure in the HEADER words
- restrictive notices

## Accepted output

| Measure | Value |
|---|---|
| Primary series | `fifils_red_ramp_readout_i16` (int16, little-endian, native_numeric) |
| Samples | 90 (one per flight; 90 flights, 14 cycles, 2017-02 to 2022-09) |
| Primary values | 276,480,000 |
| Primary bytes | 552,960,000 |
| Per sample | 3,072,000 values (6,144,000 bytes) |
| Value range | -30,566..+24,033 |
| Rail values | 0 |
| Distinct values per sample | 13,854-54,007 |
| Mode share | ≤ 0.07% |
| Constant pixel streams | 0 |
| Nearly flat pixel streams | 1,555 of 36,000 (4.3%), range < 200 codes; dead spaxels 2, 9 and 20 in later cycles; kept and disclosed |
| Dichroic | 105 µm in 70 files, 130 µm in 20 |
| Strict v2 | STRONG: nearest fdist 0.8362 (`idc_htan_hms_tcycif_rarecyte_channel_frames_u16`), best_bf 1.79 (`zl.range_pack`), gap -0.59%; no redundant series, sibling clones, fill or interleave warnings |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself (exit 0, 88 s). All 90 samples are byte-identical to the independent decoder; file and sample sha256 and manifest totals match.
- **build.sh:** local only; grep finds no network use. No credentials appear in any script.
- **Ramps:** inspected samples 0, 20, 45, 70 and 89 with struct. The streams are physical sawtooth ramps that reset every 32 readouts, with per-ramp slopes stable within about 1%. Sample 0 shows saturation near +22,000.
- **Byte order:** little-endian mean |diff| is 10-40 times smaller than big-endian. The width is honest: the full int16 range is used.
- **Dropped elements:** checked in 3 raw files: row 0 near-constant bias, column 25 housekeeping, row 17 ramps (dropped per Redux). The pixel-index mapping was spot-checked against the raw frame.
- **License:** I opened the NASA license page and the IRSA SOFIA page myself; the rights basis matches the HAWC+ precedent.
- **Novelty:** term and key searches found no FIFI-LS or SOFIA-FIFI match locally, in the registry, ledger or downstream. The `novelty.py --url` mode crashes on an unrelated recipe URL (a tool bug), so I grepped `data/SOFIA` by hand: only the HAWC_PLUS tree.
- **Volume:** 553 MB is under the cap and buys coverage of every qualifying flight; 369 accepted recipes exceed 400 MB.
- **Minor note:** the README probe paragraph says mode share ≤ 0.05%, while the realized figure in the manifest is ≤ 0.07%. This is not material.
