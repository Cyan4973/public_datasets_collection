# Umbra Hetch Hetchy Reservoir 2023 GEC spotlight SAR amplitude (uint8)

Fourteen complete Umbra Open Data X-band VV spotlight SAR **GEC** (Geocoded
Ellipsoid Corrected) detected-amplitude images of Hetch Hetchy Reservoir,
Yosemite, from July to November 2023 (Umbra-04/05/06, product SKU
UMB-SPOTLIGHT-50-1). Each sample is one collect's full-resolution raster,
stored by Umbra as single-band uint8.

## Source and license

- Bucket: `s3://umbra-open-data-catalog` (AWS Open Data, us-west-2, not
  requester-pays), prefix `sar-data/tasks/Hetch Hetchy Reservoir/`, accessed
  anonymously over HTTPS.
- License: CC BY 4.0. The AWS Open Data registry entry
  (<https://github.com/awslabs/open-data-registry/blob/main/datasets/umbra-open-data.yaml>)
  says: "All data is provided with a Creative Commons License ([CC by 4.0](https://umbra.space/open-license)),
  which gives you the right to do just about anything you want with it." Its
  resource entry covers "Umbra Spotlight collects including GEC, SICD, SIDD,
  CPHD data and metadata". Credit Umbra and keep the collect identifiers.

## Selection (`discover.sh` → `sources.tsv`)

The plan uses metadata only: a paginated ListObjectsV2 listing, then a 64 KB header
range probe for each candidate.

1. Every `*_GEC.tif` under the Hetch Hetchy prefix whose collect name starts
   with `2023-` (47 objects). All 47 have the same IFD0 layout: classic
   little-endian TIFF, Compression 1, 8-bit, 1 sample, 512×512 tiles. Later
   GECs (2024+, processor 4.x) are LZW-compressed and use a different scaling,
   so they are excluded.
2. Keep the objects of at most 90,000,000 bytes: 14 files, 62.7 to 89.4 MB,
   6305×6306 to 8191×8191 px. The next size class is 107 MB. This keeps the
   primary output at 763 MB, under the 1 GB cap with margin.
3. Order the files by object size, then by collect name.

`sources.tsv` pins the key, URL (`%20`-encoded), size, S3 multipart ETag
(8 MiB parts), dims and tile count of each object.

## Conversion

- Only IFD0 (full resolution) is read. The 4–5 GDAL overview IFDs are ignored.
- Tiles are assembled row-major, and the padding of the right and bottom edge
  tiles is cropped. Each output file holds H×W uint8 values, one per GEC,
  stored at
  `samples/<id>/gec_amplitude_u8/<ordinal>_<collect>.u8`.
- No scaling, resampling or tiling is applied.

## Missing values

The GECs declare no GDAL_NODATA tag. Value 0 is kept as stored: it is the
clipped lowest-amplitude bin (water, shadow, speckle troughs). Probes put it at
3–12 % of pixels. Per-sample `zero_fraction`, `top_value_share`, mode, mean
and entropy are recorded in `samples.jsonl`. Build and verify reject a sample
when any of these holds:

- more than 35 % zeros, or one value taking more than 35 % of pixels
- fewer than 128 distinct values
- mean outside [20, 100]

Verify also fails when the per-scene means differ by more than 2.5×, which
would indicate a change of scaling regime.

## Scripts

- `download.sh` fetches the 14 objects (1,095,060,408 bytes) with resumable
  curl. It then checks each object's size and recomputed multipart ETag, the
  IFD0 layout (rejecting BigTIFF, LZW and other compressions, non-8-bit data,
  strips, and tiles other than 512), the pinned dims and a non-constant
  central tile.
- `build.sh` decodes the files with `scripts/gec_tiff.py` and writes the index
  and `filtered/<id>/build_summary.json`.
- `verify.sh` uses `scripts/verify.py`. This is an independent TIFF reader that
  re-derives every row by direct seeks into the tiles. It byte-compares the
  result with the samples, re-checks the statistics and policy, and checks the
  manifest totals.

## Notes

- Novelty: this is the first commercial very-high-resolution X-band
  detected-amplitude product in the corpus. The u8 SAR neighbours are dB-law
  planetary mosaics (Magellan F-MIDR, Cassini BIDR sigma0). The only other
  Umbra family, `umbra_spotlight_sicd_complex_slc_f32`, uses a different
  product file (complex SICD NITF), a different quantity (complex SLC I/Q,
  float32) and different collects, none of them at Hetch Hetchy.
- Author-phase pre-gate: Strict v2 was run on 6 tile-row strips (2 from each of
  3 collects, 22 MB fetched by range requests). Verdict OK, not redundant. The
  nearest family was the local Healy EM122 beam-quality u8 at fdist 0.127, and
  no clone criterion was met. Magellan and Cassini were not among the 10
  nearest.
- The self-test of the decoders on synthetic tiled TIFFs passed: LONG and
  SHORT offsets, edge padding, an overview IFD, and rejection of LZW and
  BigTIFF. Both decoders also reproduce a real tile row exactly.
