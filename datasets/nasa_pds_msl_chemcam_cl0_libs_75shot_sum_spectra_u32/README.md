# MSL ChemCam cl0 passive onboard 75-exposure sum spectra (uint32)

Raw ChemCam `cl0` EDR products from the MSL ChemCam LIBS EDR volume
(`MSL-M-CHEMCAM-LIBS-2-EDR-V1.0`, volume `mslccm_0xxx`, PDS Geosciences Node).
Each kept product holds one 6444-pixel UV+VIO+VNIR spectrum. It is the
ChemCam body unit's onboard sum of 75 CCD exposures, stored natively as
big-endian `uint32`. The recipe emits it unchanged as one little-endian uint32
sample per product.

## What cl0 actually is (correction to the candidate card)

The candidate card called these "LIBS 75-shot co-added emission spectra".
Probing showed otherwise.

- Every cl0 product probed declares `LASER_MODE = "NO"`: 48 products spread
  evenly over the whole 17,841-product list (sols 360-4906) plus all 37 of
  sol 1000. Not one shows the plasma emission-line spectrum of LIBS. A
  narrow-peak count found 0-21 weak features per product, and the spectrum
  maximum always lies on the broad UV hump.
- The spectra are smooth continua. The UV spectrometer shows a broad hump
  peaking near pixel 924-1108 at 0.4-1.2 million summed DN. The VIO and VNIR
  continua sit a few thousand to ~100k DN above a summed bias floor of
  ~24,500-26,000 DN.
- `INSTRUMENT_ELEVATION` (rover frame) is +10° to +78° for most products
  (sky) and about −29° for a minority (ground). On sol 1000 the 37 products
  are a 25-minute sequence (`ccam01000`) at two pointings (30.7° and 73.0°)
  that precedes the sol's LIBS raster (`ccam02000`, cl5). This matches
  ChemCam passive sky / passive surface spectroscopy.
- `SPEC_IMAGE_TYPE = 3` and header `SPECTYPE = 3` ("1D average spectra");
  `N_SHOTS = N_SHOTS_2_AVG = 75`. Here a "shot" is a CCD exposure with the
  laser off, not a laser shot.

The recipe therefore describes the material as **passive (laser-off) onboard
75-exposure summed spectra**. The dataset id, which comes from the card, keeps
"libs" only because the products live in the LIBS EDR volume.

The card's header offsets were also wrong, as the screener noted. The binary
`CCAM_LIBS_HEADER` sits at `(^CCAM_LIBS_TABLE − 1) × 2056 + START_BYTE − 1`.
`START_BYTE` (1-based) is 555 in the standard layout, but 755 in
autofocus-offset products. The recipe derives both offsets from the label.
Bytes 15, 29, 30 and 31 of `ccam_libs_header_v4.fmt` (1-based) are SPECTYPE,
SNSHOTS, SNAVERGED and SSKIPPED.

## Selection

- `discover.sh` (metadata only) reads the volume MD5 manifest
  `mslccm_0xxx_261207.md5`. It lists 17,841 cl0 `.dat` products in 699 sol
  directories (sol 43 to sol 4960).
- Each sol's cl0 products are sorted by name (SCLK) and split into two halves,
  giving 1,383 slots. A sol with a single product has one slot.
- Each half has up to three pinned candidates at positions `m/2`, `m/6` and
  `5m/6`, in priority order: 3,887 candidates, about 200 MB. These go into
  `sources.tsv` with their volume-manifest MD5.
- `build.sh` keeps, per slot, the first candidate that passes all of:
  - **label:** laser off, `DARK_SPECTRA_MODE "PRE_ONLY"`,
    `INSTRUMENT_FOCUS_MODE "NO_FOCUS"`, `N_SHOTS 75 / N_SHOTS_2_AVG 75 /
    N_SHOTS_2_IGNORE 0`, gain 0, `SPEC_IMAGE_TYPE 3`, `COMPLETE_CHECKSUM_PASS`,
    and the standard one-spectrum layout.
  - **binary header:** DATAID 0xDD, SPECTYPE 3, SNSHOTS 75, SNAVERGED 75,
    SSKIPPED 0, consistent byte counts.
  - **signal:** max ≤ 1,228,725 (= 75 × 16383), at least 1000 distinct values,
    and max ≥ 200,000.

  The candidates skipped this way are 5- and 40-exposure sums,
  autofocus-offset products, garbage headers, and a population of dark-like
  frames peaking at 0.07-0.12 M. On sol 1000 the dark-like frames come every
  9th product.
- With at most two products per sol, taken from different halves of the
  sequence, consecutive near-identical exposures are avoided.

## Realized output (build 2026-12-23)

- 636 samples × 6444 uint32 = 16,393,536 bytes, from 319 distinct sols
  (sols 360-4960). The chosen candidate was priority 1 in 567 slots,
  priority 2 in 64 and priority 3 in 5.
- 747 of the 1,383 slots have no passing candidate; they are listed in
  `build_summary.json`. Candidate skip reasons: 5-, 40- or 1-exposure sums
  (1,645), INSTRUMENT_FOCUS_MODE UNK (196), BASELINE (121) or AF_OFFSET (15),
  low-signal dark-like frames (64), DARK_SPECTRA_MODE NONE (12). Before sol
  360 every candidate fails, mostly as 5-exposure sums.
- Sky 508 / ground 128 by the sign of INSTRUMENT_ELEVATION. Values range from
  24,381 to 1,228,725; 46.7% of stored values exceed 65,535 and 16,870 sit at
  the 75 × 16383 ceiling.
- One archived product (`cl0_776201380edr_f1080792ccam02266m1`) carries a
  trailing LF after its last record, and its volume MD5 covers that byte.
  Transport validation tolerates exactly that one extra LF. The product itself
  is rejected by the label filter (focus mode UNK).

## Files

- `discover.sh`: how `sources.tsv` was produced (no content probing).
- `download.sh`: whole-file curl GETs, 4 in parallel, without `-C -` (the host
  has answered range requests with 416). Validates each file against its MD5
  and the attached ODL label, and writes `download_inventory.json`.
- `build.sh` runs `scripts/cl0.py build`.
- `verify.sh` runs `scripts/verify_cl0.py`. This is an independent ODL tree
  parser and `array('I')` decoder. It re-derives the selection, byte-compares
  every sample, and checks index fields, payload uniqueness and manifest
  totals.

## License

The DataCite record of this data set (DOI `10.17189/1519439`, Site ID
`MSL-M-CHEMCAM-LIBS-2-EDR-V1.0`) lists two rights statements: "This is a work
of the U.S. Government and is not subject to copyright protection in the
United States", and Creative Commons Zero v1.0 Universal (SPDX `cc0-1.0`).

## Relation to existing recipes

- `nasa_pds_msl_chemcam_libs_edr_spectra_u16` uses cl5 products from the same
  volume: per-shot laser-on LIBS, 14-bit DN in uint16.
- `pds_msl_chemcam_libs_ccs_calibrated_spectra_f64` uses calibrated LIBS RDR
  products.

This recipe uses neither those files nor those shots. It takes a different
product type (cl0), a different measurement (passive radiance, laser off) and
a different native storage (onboard uint32 sums with real 32-bit range).
