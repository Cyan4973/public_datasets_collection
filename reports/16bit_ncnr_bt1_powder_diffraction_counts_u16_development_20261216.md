# NCNR BT-1 neutron powder diffraction counts uint16 development

## Outcome

Accepted `ncnr_bt1_powder_diffraction_counts_u16` from the NIST Center for
Neutron Research public raw-data archive.

This family is distinct from the accepted `ncnr_ng7sans_ornl_detector_counts_i16`.
That recipe preserves 128x128 small-angle-scattering area-detector frames from
the NG7 SANS instrument (VAX binary). This recipe preserves 1D step-scan counts
from the 32 He-3 detectors of the BT-1 high-resolution powder diffractometer
(ICP ASCII). It is also distinct from `zenodo_powder_xrd_patterns_f32`, which
holds processed X-ray powder intensities as float32. This is the first neutron
raw-count powder family and the first 16-bit 1D powder-diffraction family
(`new_content_same_modality`).

## Source and rights

- Source: `https://www.ncnr.nist.gov/pub/ncnrdata/bt1/` (DOI 10.18434/t4201b),
  with anonymous JSON-LD listings that report `contentSize` and `sha256` per file.
- Discovery: 2,659 listings crawled 2026-12-16; 34,773 `.bt1` files, of which
  30,436 are eligible (numeric cycle directory, 10,000..200,000 bytes, sha256
  listed).
- Pinned subset: every 2nd eligible file by sorted path (offset 1), skipping
  repeated sha256. That gives 15,218 files, 680,979,074 bytes, 184 cycles, each
  pinned by path, size and server sha256 in `sources.tsv`.
- License: the NCNR Data Management Plan grants "unrestricted use and
  distribution of all NCNR raw data" (raw measurement counts from NCNR
  instrument data acquisition), with attribution to the researchers, NCNR and
  any instrument grants. It is the same grant as the accepted NG7 SANS recipe.

## Shape and conversion

Each natural record is one ICP raw step-scan file. Per 2-theta step it holds a
`$ M4=` line, an optional numeric auxiliary `$` line, and exactly #Det = 32
comma-separated counts. Files from 1994-96 are a step-major count stream with
no `$` lines.

The 32 counts of every step are parsed strictly and the steps x 32 matrix is
transposed to detector-major (detector 1's sweep first). The values are written
exactly as little-endian uint16. Any step without exactly 32 counts rejects the
file. Files with any count above 65,535 are rejected, never clipped. Monitor,
angle, auxiliary and header values and free text are not emitted.

Selection keeps RAW type, NEUT monitor preset, 32 detectors, Cu(311)
monochromator (lambda about 1.54 A), at least 1,000 values, at least 16
distinct values, and the first copy of each payload.

## Accepted output

- Pinned source files: 15,218
- Kept: 6,719. Excluded: non-Cu311 8,004; TIME preset 257; non-angle scans
  193; short 1; low information 2. Rejected: count >65,535 7; parse error 35.
- Primary samples: 6,719 (184 stream layout, 6,535 block layout)
- Primary values: 41,086,976
- Primary bytes: 82,173,952
- Minimum sample: 1,152 values
- Median sample: 6,432 values (201 steps x 32)
- Maximum sample: 6,464 values
- Cycles: 178, from 199404 to 202009
- Per-sample maxima: 20 to 64,964 (median 1,097)
- Aggregate decoded SHA-256 (samples concatenated in index order):
  `2b7b979684a71e23463dc15164978a9f08f4eadb7e74ded8966d32cb96a7f68e`
- Strict v2: OK, best_bf 2.365 (zl.delta_int), gap_pct 0.09; nearest
  `tr_ood:nanopore_raw_signal_i16` at fdist 0.242.

## Judge checks

- `gate.py staging/ncnr_bt1_powder_diffraction_counts_u16`: PASS, no warnings.
- `verify.sh` run by the judge: ok, with decisions identical to the build. The
  verifier is an independent grammar-based decoder that byte-compares every
  sample.
- Independent re-parse: a separate judge parser re-decoded 35 raw files (30
  random, 3 stream-layout 1994 files, the max-count and min-count samples) and
  matched the stored samples byte for byte.
- Ordering: detector-major lag-1 mean |diff| is 2-8x lower than step-major
  source order, including on stream files.
- Value distribution over all 41.1M values:
  - 0.21% zeros; 16.8% of values exceed 255.
  - 6,041 samples have max >255 and 4 have max >32,767.
  - u16 is the honest width; nothing is widened or hollow.
- Homogeneity:
  - All kept rows are CU311 with wavelength 1.539-1.540 A and 32 detectors.
  - The monitor preset varies the count level only.
- Duplicates: no 64-value-prefix collisions and no identical detector sweeps
  among the 6,719 samples.
- Rights: the judge opened the NCNR DMP page and confirmed the grant covers raw
  counts on `pub/ncnrdata`.
- Scripts and personal data: no credentials in any script. Free-text sample
  descriptions are not copied, and experimenter directory handles appear only
  in public source paths.
- Novelty:
  - `novelty.py --url` matches only the shared NCNR archive root (NG7 SANS).
  - Type, instrument and archive queries return 0.
  - The vocabulary shows 1D powder XRD at f32 only.
- Scope: the manifest name now states 1994-2020, which matches the realized
  cycles 199404..202009 (the previous repair).
