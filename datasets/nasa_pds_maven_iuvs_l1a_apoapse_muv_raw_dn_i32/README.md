# MAVEN IUVS L1A apoapse MUV raw detector DN cubes (int32)

Raw detector DN cubes from the MUV channel (about 180-340 nm) of the
Imaging Ultraviolet Spectrograph (IUVS, LASP) on NASA's MAVEN Mars orbiter,
recorded during apoapse disk scans. Data come from the NASA PDS Atmospheres
Node PDS4 bundle `iuvs_raw_bundle`, collection `l1a/disk`, product version
`v13_r01`. Each sample is the primary HDU of one Level-1A observation file:
a `[NAXIS3 integrations][133 spatial bins][15 spectral bins]` cube of
onboard-binned raw counts, stored as little-endian int32 in the native FITS
axis order.

## Source and license

- Archive: https://pds-atmospheres.nmsu.edu/PDS/data/PDS4/MAVEN/iuvs_raw_bundle/
  (`l1a/disk/<yyyy>/<mm>/mvn_iuv_l1a_apoapse-orbitNNNNN-muv_<time>_v13_r01.fits`,
  each with a PDS4 label `<stem>.xml`).
- License: NASA science data license, https://science.data.nasa.gov/about/license:
  "Unless the data file is marked with a restrictive notice or license, data
  that is provided from a NASA-led mission including observations,
  engineering, calibration, and auxiliary data are licensed as Creative
  Commons Zero." MAVEN is a NASA Mars Scout mission. The FITS header
  COMMENT cards ask users to contact the PI and to give acknowledgement and
  version numbers. That is a courtesy request, not a restrictive notice.
  The recipe keeps the citation and the version.

## Pinned observing regime (homogeneity)

A 1,310-file header survey (10 evenly spaced files per month, 2014-10 to
2025-12) found more than 20 distinct binning, integration-time and MCP-gain
combinations among apoapse MUV files. They differ in bin geometry, in DN
scale (MCP gain) and in exposure, so mixing them would mix compression
regimes. The recipe keeps one regime only, the dayside apoapse disk-imaging
mode used from late 2020 to 2025:

| card | pinned value |
|---|---|
| XUV | `MUV` |
| BIN_TBL | `LINEAR 0,18 linear_0074` |
| NAXIS / NAXIS1 / NAXIS2 | 3 / 15 (spectral bins) / 133 (spatial bins) |
| SPE_OFS / SPE_SIZE | 206 / 34 px per spectral bin |
| SPA_OFS / SPA_SIZE | 103 / 6 px per spatial bin |
| INT_TIME | 0.400 s |
| MCP_VOLT | 595.482 V |
| N_FILL | 0 (no absent bins) |
| BLANK | -1, and no -1 value may occur |
| NAXIS3 | >= 20 integrations (stub files dropped) |

Excluded: FUV files, `muvdark`/`fuvdark` files, echelle and non-apoapse
modes, the other binning tables (including `linear_0072`, which has the same
geometry, and its 645.746 V MCP variant used in 2020), the nightside
`186x33` 800 V mode, and every pre-2020 geometry. Only `v13_r01` is used, and
observations that also have an `_r02`/`_r03` revision in the listing are
skipped, so the label (which has no version in its name) always describes the
fetched r01 file.

## Selection

`discover.sh` + `scripts/discover.py` work month by month (2020-06 to
2025-12). Each month's time-ordered file list is split into 3 equal
segments. In each segment the script probes candidates from the middle
outward (a 2880-byte range GET of the header) and takes the first file that
matches the regime on an orbit not yet used that month. That gives up to 3
observations per month, spread over the month. Months in which the regime
was not flown give fewer or none. The PDS4 label of each pick must describe
the same primary array: file_name, `SignedMSB4`, axes Time/Line/Sample =
NAXIS3/133/15, offset 2880, and the next HDU at 2880 plus the padded data
length. `files.tsv` pins the month directory, stem, orbit, CAPTURE time,
NAXIS3, header bytes, slice bytes, header SHA-256, label size and SHA-256,
and mirror angle.

## Download (byte ranges only)

Whole L1A files are about 10 MB; most of that is geometry and engineering
tables. `download.sh` fetches only bytes `[0, 2880 + 4*N)` of each file: the
primary header plus the `N = NAXIS3*133*15` int32 values. The range must come
back as HTTP 206, and `--max-filesize` guards against a server that ignores
the range. Partial slices resume. Before promotion, each slice must have the
pinned size and header SHA-256 and must pass a full re-check of the regime
cards. Labels are promoted only at the pinned size and SHA-256.
`slices.sha256` is written at the end, and `build.sh` refuses a slice that
changed after download.

## Conversion

`struct`/`array` decode of the big-endian int32 primary array (BITPIX 32, no
BSCALE/BZERO), byte-swapped to little-endian, written unchanged as
`samples/<id>/iuvs_apoapse_muv_raw_dn_i32/<stem>.i32`. Nothing is clipped,
scaled or reordered. A structurally valid file is withheld, not repaired, if
it contains BLANK or negative values, has fewer than 256 distinct values, or
has one value covering more than 50% of the cube. Withheld files are recorded
in `filtered/<id>/ingest_stats.json`, and more than 10% withheld is fatal.

Realized build: of the 128 pinned files, one is withheld
(`mvn_iuv_l1a_apoapse-orbit12830-muv_20201126T000957`, 32 integrations,
only 242 distinct values). Output is 127 samples, 41,837,145 int32 values,
167,348,580 bytes, from 127 orbits in 44 months (2020-12 to 2025-08).
105 of the 127 cubes have a maximum above 65,535, and 4,246,880 values
(10.2%) exceed 65,535.

## Value character (authoring probes)

Three probed cubes (2022-06, 2024-03, 2024-12) gave the following:

- min 158-196, median 2,526-25,648, max 29,576-438,272.
- 10k-23k distinct values per cube.
- Every value is even.
- 0-16% of values exceed 65,535.
- The bright dayside cubes use bits 16-19. Cubes dominated by a dim scene
  stay below 65,535.
- zlib-9 compresses 1.8-2.2x and xz 2.7-3.1x.

The index records min, max, median, distinct count, the count above 65,535,
and the odd-value count for every sample.

## Verification

`verify.sh` runs the synthetic self-test (`scripts/selftest_iuvs.py`), then
`scripts/verify_iuvs.py`. The verifier does not import the builder. It has
its own card reader and regime pins and uses `struct` instead of
`array.byteswap`. It re-derives every sample from its slice, byte-compares,
recomputes the index statistics from the stored int32 values, re-derives the
withheld set, rejects stray files and degenerate cubes, and checks the
manifest totals.
