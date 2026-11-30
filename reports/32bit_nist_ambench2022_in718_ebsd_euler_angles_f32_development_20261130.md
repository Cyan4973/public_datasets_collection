# AM Bench 2022 IN718 EBSD orientation-map float32 development

## Outcome

Accepted `nist_ambench2022_in718_ebsd_euler_angles_f32` from the NIST Public
Data Repository record mds2-2767 (AM Bench 2022 IN718 serial sectioning),
RMM version 1.2.1.

This is the first crystal-orientation field in the corpus at any width. The
corpus already has EBSD material, but of other kinds:
- detector patterns: `zenodo_nordif_ebsd_kikuchi_patterns_u8` and
  `zenodo_silicon_diffraction_tiff_u16`;
- pattern-quality rasters: `zenodo_nakhlite_ebsd_band_contrast_slope_u8`.

This recipe instead holds the solved per-pixel crystal orientation (Bunge
Euler angles) and the dictionary-indexing match score.

## Source and rights

- Record: `ark:/88434/mds2-2767`, DOI 10.18434/mds2-2767, version 1.2.1.
  Files are in `Section Data/EBSD_Indexed Sections/`; there are 512 per-section
  EMsoft `.ctf` maps (sections 13–525, section 95 absent).
- Selected files: 28 sections at sorted-list index `round(i*511/27)`, about
  every 19th section and about 40 µm apart: 13, 32, … 506, 525. Each file's
  size and sha256 are pinned in `sections.tsv` from the record.
- Downloaded bytes: 890,866,704 of `.ctf` text, plus the about 4.7 MB RMM JSON
  (895,539,666 in total).
- License: the record's license field is `https://www.nist.gov/open/license`,
  with accessLevel `public`. The license page covers NIST works under
  17 U.S.C. §105 and grants modification and redistribution with
  acknowledgement of NIST. Authors are AFRL (US Government), NIST and LLNL,
  released by NIST under that statement. `download.sh` re-checks the license
  and accessLevel on every run. The accepted
  `nist_ammt_overhang_x16_meltpool_camera_u8` relies on the same license.

## Shape and conversion

- Natural record: one serial section's EBSD map, a 750 × 750 grid at 1.0 µm
  step (562,500 pixels). Each map becomes one row-major (scan_y, scan_x)
  little-endian float32 raster per field.
- Series:
  - `ebsd_euler1_f32`: Bunge φ1, degrees, 0–360
  - `ebsd_euler2_f32`: Bunge Φ, degrees, 0–61.532 (cubic fundamental zone)
  - `ebsd_euler3_f32`: Bunge φ2, degrees, 0–360
  - `ebsd_di_dot_product_f32`: the EMsoft dictionary dot product from the
    `.ctf` MAD column (header `MAD=CI`), 0.77736–0.89213
- Conversion: each decimal string (at most 3 fractional digits for angles,
  5 for the dot product) is rounded once to the nearest float32. Every stored
  value formats back to the exact source decimal.
- Not emitted: X, Y, Phase, Bands, Error, BC and BS.
- Label quirk: EMsoft writes the X/Y labels with an off-by-one. Row 0 is
  labelled (0,0) and row k ≥ 1 is labelled ((k-1)%750+1, (k-1)//750). Both
  parsers require exactly this sequence on every row, and the physical order is
  plain row-major.
- Masked pixels (Error = -3) are kept unchanged:
  - Sections 13–184: 0.03–0.05% of pixels.
  - Section 203 onward: 21.1–38.2%, in a contiguous L-shaped block along the
    right and bottom edges, consistent with a scan window wider than the
    specimen leg.
  - The per-sample share is recorded in the index as
    `masked_error_minus3_fraction`.

## Accepted output

- Primary series: 4, each with 28 samples of 562,500 values (2,250,000 bytes)
- Primary samples: 112
- Primary values: 63,000,000
- Primary bytes: 252,000,000
- Median sample: 562,500 values
- Distinct values per sample:

  | series | distinct values |
  |---|---|
  | Euler1 | 239,573–282,222 |
  | Euler2 | 51,341–55,998 |
  | Euler3 | 252,075–281,805 |
  | dot product | 5,674–9,648 |

- Largest single-value share in any sample: 0.096%
- Masked share: min 0.0003, max 0.3821, mean 0.1986
- Aggregate SHA-256 (samples sorted by series and section):
  `b451289c62c1e5bdc80ba73be4e22dd276c2473e36f917d415ed7e7572324563`
- Build takes about 38 s; verify takes about 90 s.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings: 112 samples,
  252,000,000 bytes, widths [32].
- **verify.sh:** re-run by me; `verify_status=ok`.
  - It re-hashed all 28 `.ctf` files and re-parsed them with an independent
    parser.
  - It compared every stored value byte-for-byte with the float32 nearest to
    the source decimal, and checked the decimal round-trip, the index fields
    and the manifest totals.
  - `build.sh` reads only `.data/downloads`.
- **Bytes** (`struct`, sections 13, 203, 355, 525):
  - The bit patterns are IEEE float32. The dot-product exponent is always 126.
  - Spatial coherence confirms physical row-major order. The share of
    neighbouring pixel pairs within 5° summed Euler difference is:

    | neighbour | share within 5° |
    |---|---|
    | horizontal | 0.81 |
    | vertical (lag 750) | 0.83 |
    | lags 749 and 751 | 0.76 |
    | lag 1000 | 0.0002 |

  - Line-start pixels matched the pixel below on 686 of 748 lines.
- **Near-duplicates:** none between selected sections. Exact pixel match is
  0%, and 0.01–3.8% of pixels are within 5° for adjacent selected pairs.
- **Masked blocks:** they are real noise-indexing output, not fill:
  - 45% of masked Euler2 values fall in 20–30°, the usual dictionary bias for
    noise patterns.
  - Masked dot-product mean is 0.80–0.81, against 0.835–0.846 unmasked.
  - The neighbour pair share within 5° is 0.05–0.08 masked, against 0.79–0.82
    unmasked.
  - I accepted them as the native published map. They are documented, and the
    index records the share per section.
- **Rights:** the license and accessLevel are confirmed in the downloaded
  record.json, and the NIST open-license page was read. No credentials and no
  personal payload.
- **Novelty:** `novelty.py` checks by URL, terms, vocabulary and
  type/instrument/archive found no orientation-map family locally or
  downstream. zlsim breadth is OK; nearest distances are 0.064–0.094
  (susy_feat_015, google task CPI, IMAT neutron projections, urban DAS).
