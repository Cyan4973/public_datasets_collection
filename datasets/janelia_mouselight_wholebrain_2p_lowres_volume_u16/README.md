# Janelia MouseLight whole-brain serial two-photon low-resolution volumes (channel 0), uint16

Ten complete whole mouse-brain fluorescence volumes from the Janelia MouseLight
project. Each one is the channel-0 `default.0.tif` of a brain: the coarsest
(level 0) Horta octree rendering of a stitched serial two-photon tomography
acquisition. The volumes are decoded from multi-page uncompressed 16-bit TIFF
and emitted unchanged as little-endian uint16, in z/y/x order, one sample per
brain.

- Source: AWS Open Data bucket `janelia-mouselight-imagery`
  (<https://registry.opendata.aws/janelia-mouselight/>). The bucket README
  says each `images/<date>/` prefix is one brain, and `default.0.tif` is "a TIFF
  format file containing single channel of entire image in low resolution
  used for 2-D viewer".
- License: CC BY 4.0. The registry YAML
  (`awslabs/open-data-registry/datasets/janelia-mouselight.yaml`) declares
  `License: "[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/)"`
  for the bucket ARN. `download.sh` re-checks this line.
- Output: 10 samples, 349,614,080 values, 699,228,160 bytes. Download:
  699,636,864 bytes plus two small evidence files.

## Material

Each brain is cleared, sparsely labelled with virus, and imaged block-face by
serial two-photon tomography. The tiles are stitched and rendered into an
octree. Level 0 has voxels of about 19 x 19 um in-plane and about 65 um
between pages (`transform.txt` `sx`/`sy`/`sz` in nm, `nl: 7`). Each voxel
holds a PMT-digitised intensity: imaged tissue sits on a baseline of about
11-13k with narrow noise, sparse labelled axons and somata reach the 65,520
saturation level (one brain, 2018-04-03, reaches 65,535 instead; see Caveats), and voxels outside the rendered volume are 0 (15-46% of a
middle page). The low bits use the full integer lattice: the values are
averaged, not shifted ADC codes.

## Selection (resolved 2026-12-20, see `discover.sh` and `sources.tsv`)

The bucket has 66 brain prefixes, and 58 of them contain `default.0.tif`
(4.25 GB). The first 1 MiB of every file and one middle page per brain were
probed. The files come from several renderer and microscope eras that differ
visibly:

| group | dates | layout / values | decision |
|---|---|---|---|
| older writer | 2015-06 to 2018-08 (+2020-02-01) | IFD before data, PlanarConfiguration 2 | excluded (layout differs from the kept era, PC != 1) |
| deflate | 2018-03-09 | Compression 8, 16 strips | excluded |
| **kept era** | **2018-04-03 to 2021-06-06** | strip before IFD, PC 1, PageNumber; baseline p1 about 10.8-12.9k, saturation 65,520 | **17 brains, 10 selected** |
| offset outliers | 2020-12-31, 2021-03-17, 2021-04-10, 2021-10-29 | baseline about 32.4k or 21k | excluded |
| duplicate | 2020-07-25 | byte-identical to 2020-11-26 (size and ETag) | excluded |
| 10-bit | 2019-04-17 | TiffImages.jl, max 1023 | excluded |
| later digitiser | 2021-09 to 2023-05 | baseline about 12.3k, saturation 65,532 | excluded (different era) |

The 10 brains sit at even date-rank positions `round(i*16/9)`, i = 0..9, of
the 17-brain era list: 2018-04-03, 2018-12-01, 2019-08-08, 2019-09-06,
2019-10-31, 2020-01-13, 2020-02-24, 2020-04-15, 2020-11-26 and 2021-06-06.
Taking all 17 would have meant about 1.26 GB of primary output, above the cap.
`default.1.tif`, the second fluorophore channel, is never fetched.

## Scripts

- `download.sh`: runs the self-test, fetches the license YAML and the bucket
  README and checks them, then fetches each pinned TIFF with
  `curl -fL -C -` and stall-based limits. It checks each file's size, its S3
  ETag (multipart MD5 recomputed locally) and the full TIFF layout and
  geometry, and records the SHA-256 in `download_plan.tsv`.
- `build.sh`: rechecks size, ETag and layout, walks every IFD, asserts
  II / 16-bit / 1 sample / uncompressed / PlanarConfiguration 1 / same
  width and height on every page (multi-strip pages are supported), copies
  the strips in page order, and writes the index with per-volume
  statistics: shape, zero fraction, nonzero percentiles, max, distinct
  count and SHA-256.
- `verify.sh`: re-derives every volume with a separate minimal IFD reader,
  byte-compares each page, recomputes all index statistics, and checks the
  sample directory, the manifest totals and the degeneracy and era rules.

Missing values: 0 is native padding outside the brain and is kept. Build and
verify apply the same checks: zero fraction at most 0.70, nonzero p01 in
[8,000, 15,000], nonzero median in [10,000, 30,000], at least 1,000 distinct
values, max at least 20,000, no duplicate volume.

## Caveats

- This is a downsampled octree level published by the project for its 2-D
  viewer, not the raw tiles. Its values are native uint16 voxels of that
  rendering.
- Volume shapes differ per brain (128-200 pages, 336-592 rows, 456-544
  columns). The shape is recorded per sample as `shape_zyx`.
- The 2020-11-26 object is byte-identical to the 2020-07-25 object upstream.
  It is included once.
- Saturation is 65,520 in nine of the ten volumes. The earliest kept brain,
  2018-04-03, has no voxel at 65,520 and instead 266 voxels above it (256 of
  them at 65,535), out of 24.8 M. That is about 1e-5 of its voxels, so its
  baseline and noise statistics match the rest of the era.
- Zero padding is about 37-55% of each whole volume, and more at the first
  and last pages and in the in-plane margins. The Strict v2 gate samples four
  65,536-value windows per file and reports a fill warning (mode share 0.85,
  for value 0). The padding is the renderer's native out-of-brain value and is
  kept unchanged. Cropping it would change the published record.
