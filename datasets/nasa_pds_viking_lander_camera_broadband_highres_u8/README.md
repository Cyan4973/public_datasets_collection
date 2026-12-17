# Viking Lander 1 & 2 facsimile camera — broadband high-resolution raw images (uint8)

Raw images from the four Viking Lander facsimile cameras (1976-1982, Chryse and
Utopia Planitia). A facsimile camera has a nodding mirror and a single photodiode.
Each vertical mirror scan gives 512 elevation samples. The camera then steps
0.04 deg in azimuth, so an image is 512 lines x N azimuth steps. The lander
digitized each pixel to 6 bits (0-63). Ground processing multiplied it by 4, and
the archive stores the result as unsigned bytes. The values therefore lie on the
lattice 0, 4, ..., 252. The recipe writes these bytes unchanged and does **not**
divide by 4.

Source: PDS4 bundle `urn:nasa:pds:vl_image_raw` (Guinness 2024,
doi:10.17189/bj7x-1n17), PDS Geosciences Node,
<https://pds-geosciences.wustl.edu/viking/urn-nasa-pds-vl_image_raw/>.
Rights: NASA PDS public archive / NASA SMD open data policy; NASA/JPL mission
images. This is the same basis as the accepted `nasa_pds_viking2_seis_event_envelope_u8`.

## Selection

`discover.py` writes `sources.tsv`. It uses the two catalogs
(`miscellaneous/vl1_catalog.csv`, `vl2_catalog.csv`), the 19 IIS directory
listings (for sizes) and the bundle MD5 manifest (for checksums).

- Kept: diode `bb1`-`bb4`, `product_type_name = high_resolution_singlet`, target
  Mars, sampling 0.04 deg. This gives 1,360 rows (657 VL1 + 703 VL2), which
  matches the card total.
- Excluded at selection:
  - 26 rescan-dominated products: `rescan_total_samples` above 25% of the
    image width. 22 of them are "variable features experiment" frames, which
    repeat the scan at one fixed azimuth. They are a time series of one
    column, not a scene.
  - 11 products where `missing_scans` exceeds 50% of the commanded steps.
- The other excluded regimes are separate families: colour and IR triplets,
  low-resolution survey, sun diode, scan verification and calibration.
- Pinned: **1,323 products**, 518,531,231 image bytes plus 10,243,514 label
  bytes.

## Decode

For each product, offsets and dimensions come only from the PDS4 `.xml` label
(`Array_2D_Image` offset, `Line = 512`, `Sample = N`, `UnsignedByte`). The recipe
skips the attached PDS3 label and the 256-row SignedMSB4 histogram. It then
slices `512*N` bytes, which must end exactly at EOF, and writes them as
`samples/<id>/vl_broadband_highres_dn_u8/<name>.u8` in stored row-major order.
The embedded histogram is checked against the decoded bytes, and values that are
not multiples of 4 are counted. On 4 test products, the histograms matched and
there were 0 off-lattice values.

The catalog-derived width, `(stop-start)/0.04 + 1 + rescan - 1`, is recorded but
not enforced, because the archive caps some wide images. For example,
22i130_bb4 is expected to be 6,939 columns wide but stores 4,000.

At build time, an image is excluded if one value covers more than 80% of its
pixels or if it has fewer than 8 distinct values. Zero-filled missing-scan
columns are kept, and each index row reports its `zero_fraction`.

## Scripts

- `download.sh`: liveness check, then pinned metadata (readme, catalogs,
  inventory, MD5 manifest). It re-derives the selection and cross-checks the
  MD5 manifest and the inventory. It then makes resumable per-file curl
  fetches pinned by size and MD5, and finally runs `check_payload.py products`
  for the layout and histogram checks.
- `build.sh`: works from local files only, applies the exclusion rule and
  writes `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: independent re-derivation (csv-module catalog parse,
  regex label parse) with a byte comparison of every sample, plus index,
  manifest-total, floor and degeneracy checks.

## Realized output (build 2026-12-16)

- Download: 533,016,091 bytes. All 1,323 products matched their pinned size and
  MD5, and there were 0 histogram mismatches.
- Emitted: **1,291 samples**, 508,094,976 bytes. The median image is 225,792
  values (512 x 441). The smallest is 512 x 64 and the largest 512 x 8,001.
- Excluded at build: 32 images where one value covers more than 80% of the
  pixels (6 of them round to 100% one value); they are not inspected visually.
  They are listed in `ingest_stats.json`.
- Off-lattice values: 37,992 values in 3 products (11b167_bb3: 104,
  21f051_bb4: 34,816 = 68 x 512, 22h191_bb4: 3,072). They are
  kept unchanged and reported per image in `non_multiple_of_4`. Every other
  pixel is a multiple of 4.
- `zero_fraction` has a median of 0.00006 and a maximum of 0.79 (12e095_bb1, 512 x 126,
  missing_scans = 0). 78 images have more than 10% zeros.
- Strict v2, run locally with `tools/autocollect/strict_v2.py gate`: verdict
  STRONG, no redundant series. Nearest neighbour: openf1_brake at fdist 1.02.
  No Voyager ISS or Cassini family is among the 10 reported neighbours; the
  closest image-like family is esa_worldcover at fdist 1.58.
  - best bruteforce ratio: 3.40 (top op `zl.sparse_num`)
  - production geomean: 2.96 (gap -11.4%)
