# HydroSHEDS v1 Flow Accumulation, 30 arc-second (uint32)

**Flow accumulation (ACC)** from HydroSHEDS version 1 (WWF / USGS; Lehner et
al. 2008). For every 30-arc-second land cell (about 0.9 km at the equator),
ACC is the number of grid cells whose drainage passes through that cell,
following the conditioned, SRTM-derived D8 flow-direction grid. TechDoc v1.4
§5.4 says the count starts at the river's source with 1 rather than 0, so the
cell itself is included.

The producer stores ACC as **native uint32** GeoTIFFs, one per continental
region. The values are heavy-tailed integer counts: hillslope cells hold 1 to
10, and river channels reach 10^4 to 10^6 or more. Large rivers exceed the
uint16 range everywhere. Values such as 281,630 already appear in one
128 x 128 tile of the au raster probed during authoring. The top byte is
expected to stay zero, because no basin reaches 16.7 M cells at this
resolution.

## Scope and natural record

- One sample per **core continental raster**, six in total:
  `af, as, au, eu, na, sa`, in that order. Each sample is one source GeoTIFF
  `hyd_<region>_acc_30s.tif`.
- The source has no finer natural record at this product and resolution:
  each region ships as one raster. That is why the sample count is low (6) and
  the samples are large (tens of millions of values). Following the
  collect-not-prepare rule, the rasters are not tiled into smaller samples.
- `ar`, `si` and `gr` (Arctic, Siberia, Greenland) are left out. Counting the
  tiles that touch land gives an upper bound of about 216 M valid cells
  (about 862 MB) for the six core regions, and about 297 M (about 1.19 GB) with
  all nine regions. Nine regions could break the 1 GB cap, so the recipe keeps
  the six core regions.
- Download: 6 zips, **146,276,359 bytes**. Each zip stores, uncompressed, the
  GeoTIFF and a copy of the TechDoc PDF.

| region | zip bytes | raster (W x H) | upper-left corner | tiles | tiles touching land |
|---|---:|---|---|---:|---:|
| af | 32,036,819 | 8880 x 8760 | 19 W, 38 N | 4830 | 2617 |
| as | 26,953,393 | 11400 x 6840 | 57 E, 57 N | 4860 | 2343 |
| au | 14,876,849 | 10320 x 9720 | 94 E, 25 N | 6156 | 1760 |
| eu | 29,417,889 | 11400 x 8640 | 25 W, 84 N | 6120 | 2676 |
| na | 23,043,980 | 10320 x 6960 | 138 W, 63 N | 4455 | 2095 |
| sa | 19,947,429 | 7320 x 8520 | 93 W, 15 N | 3886 | 1668 |

Realized valid-cell counts, sample sizes, the fraction of values above 65535,
and SHA-256s are listed under "Realized output".

## Homogeneity

All samples share one product (HydroSHEDS v1 ACC), one resolution
(30 arc-seconds), one unit (number of cells), one generation process (D8 flow
routing on the same conditioned DEM) and one storage type (uint32). Only the
geography differs between regions. The recipe never mixes in the 15 s or 3 s
ACC (different cell-count scale), ACA (upstream area in hectares), the
DIR/CON/DEM layers, or the high-latitude regions.

## Missing-value policy

Cells equal to `GDAL_NODATA = 4294967295` (ocean, or outside the region's
mask) are **dropped**. All other cells are kept in raster row-major order:
north to south, and west to east within each row. Keeping the nodata cells
would turn the six rasters into about 1.96 GB, mostly a constant fill value.
The index (`nodata_count`, `value_count`) and
`filtered/<id>/ingest_stats.json` record the per-region valid and nodata
counts. `verify.sh` re-derives these counts independently, requires
valid + nodata = width x height, and confirms that no 0xFFFFFFFF remains. A
kept value below 1 is fatal in both build and verify, because the TechDoc says
counts start at 1. The edge padding of the right and bottom tiles lies outside
the raster; it holds zeros in the real files and is cropped, never emitted.

## Conversion

1. `download.sh` fetches each zip with resumable curl
   (`-C - --speed-limit 1024 --speed-time 120`) into `.part`. Before renaming
   a zip into place, it checks:
   - the exact size and the Backblaze `x-bz-content-sha1`
   - `scripts/hydroacc.py check-zip`: exactly two stored members (the GeoTIFF
     and the TechDoc), pinned member sizes and CRC32s, and `testzip()`
   - the GeoTIFF layout read from the IFD: classic little-endian TIFF,
     BitsPerSample 32, SampleFormat 1, Compression 5, Predictor 1, 128 x 128
     tiles, GDAL_NODATA, 1/120-degree scale, and the pinned origin and
     dimensions
   - a decode of the largest tile, which must give plausible ACC values

   It records the SHA-256 of each zip in `downloads/<id>/download_plan.tsv`.
2. `build.sh` first runs the self-test: LZW round trips, plus synthetic tiled
   GeoTIFFs whose sizes are not multiples of the tile size, with junk edge
   padding, nodata, predictor 2, compression 1 and clear codes, all packed in
   a stored zip and run through the real region decoder. It then decodes the
   six rasters with a pure-Python TIFF-LZW decoder (MSB-first, 256 = clear,
   257 = EOI, early change). Every tile must decode to exactly 65,536 bytes.
   Tile rows are decoded in parallel (`HYDROACC_WORKERS`, default
   min(24, nproc)), cropped, filtered and streamed in order to
   `samples/<id>/acc_30s_valid_cells_u32/hyd_<region>_acc_30s.bin`. The index
   goes to `index/<id>/samples.jsonl`, with extra fields: region, raster size,
   nodata_count, min, max, count_gt_65535, count_gt_16777215 and sha256.
3. `verify.sh` uses `scripts/verify_hydroacc.py`, an **independent** decoder.
   It has its own ZIP central-directory walk instead of `zipfile`, its own IFD
   reader, and a prefix/suffix chain-walk LZW with a different bit reader. It
   self-tests on synthetic inputs, then for each region:
   - re-derives the valid-cell stream and compares it byte-for-byte with the
     sample
   - recomputes the member CRC32
   - re-checks counts, the absence of 0xFFFFFFFF, min ≥ 1 and max > 65535
   - requires at least 10,000 distinct values and that value 1 makes up at
     most 90% of the region
   - re-checks the index fields, SHA-256 and manifest totals

During authoring, the two decoders matched byte-for-byte on six real au tiles
fetched by range GET. These covered the three largest land tiles and three
right-edge tiles, whose padding columns hold 0. `read_layout` with the pinned
specs passed on all six real IFDs. Mutation tests confirmed that the
self-test catches each of these bugs: no cropping, no row cropping, no
predictor, nodata kept, and LZW without early change.

## License

HydroSHEDS Technical Documentation v1.4
(`https://data.hydrosheds.org/file/technical-documentation/HydroSHEDS_TechDoc_v1_4.pdf`,
sha256 `66d20ae9365c9c4a410a5af4bd27954ae6a736dce8f45f2fd1475f0fdfa407e4`;
an identical copy ships inside every zip), **section 7.1 License agreement**:

> All core data of HydroSHEDS version 1 (as described in this document and
> defined in Appendix A) are free for non-commercial and commercial use. For
> all regulations regarding license grants, copyright, redistribution
> restrictions, required attributions, disclaimer of warranty,
> indemnification, liability, waiver of damages, and a precise definition of
> licensed materials, please refer to the License Agreement as provided in
> Appendix A.

Product page: "The core products of HydroSHEDS v1 are freely available for
scientific, educational and commercial use."

**Caveat for reviewers.** Appendix A is a custom WWF license agreement, not a
Creative Commons license. It grants use and reproduction in order to
integrate the data into Derivative Works (§2.1.1). It allows distribution
only when the data are incorporated into Derivative Works under an end-user
agreement at least as protective (§2.1.2), and it says: "In no event shall
Licensee license or distribute the Licensed Materials as a stand-alone
product." It also requires the Exhibit B attribution statement
("... incorporates data from the HydroSHEDS version 1 database which is
© World Wildlife Fund, Inc. (2006-2022) and has been used herein under
license ...").

This repository stores only the recipe, and training use falls under "use".
However, redistributing the decoded rasters as a stand-alone dataset would
not be covered. The terms are comparable to the custom terms of the accepted
Citi Bike recipes (`LicenseRef-Citi-Bike-System-Data`).

Required citation (TechDoc §7.2):
Lehner, B., Verdin, K., Jarvis, A. (2008): New global hydrography derived from
spaceborne elevation data. Eos, Transactions, AGU, 89(10): 93-94. Data
available at https://www.hydrosheds.org.

## Novelty

`novelty.py` found no hydrography or drainage-network raster in the local
recipes, the registry, the ledger or the downstream corpus. The nearest
accepted rasters are elevation (DEM, int16) and categorical or smooth
geophysical products. ACC is a topology-derived count field: mostly tiny
values, with sparse multi-million spikes along channel lines. This is
`new_quantity` within the geospatial-raster modality, not a new modality.
`zlsim.py` decides byte-level redundancy after the build.

## Realized output

Build of 2026-11-29 (`build.sh` about 5 s, `verify.sh` about 26 s on 24
workers). The gate passes. There are 6 samples, 161,137,127 uint32 values and
644,548,508 bytes, with a median of 27,969,985 values per sample.

| region | valid cells | nodata cells | min | max | > 65535 | distinct | value = 1 | sample bytes |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| af | 36,805,018 | 40,983,782 | 1 | 4,337,959 | 63,770 (0.173%) | 112,785 | 52.1% | 147,220,072 |
| as | 30,269,829 | 47,706,171 | 1 | 3,588,262 | 68,754 (0.227%) | 115,167 | 51.8% | 121,079,316 |
| au | 14,066,119 | 86,244,281 | 1 | 1,058,914 | 10,394 (0.074%) | 46,312 | 51.7% | 56,264,476 |
| eu | 31,985,951 | 66,510,049 | 1 | 2,931,599 | 53,111 (0.166%) | 101,150 | 48.8% | 127,943,804 |
| na | 25,670,141 | 46,157,059 | 1 | 4,898,514 | 54,682 (0.213%) | 101,372 | 51.7% | 102,680,564 |
| sa | 22,340,069 | 40,026,331 | 1 | 6,965,746 | 51,722 (0.232%) | 97,780 | 52.8% | 89,360,276 |

Width honesty: the producer stores uint32, and every region exceeds uint16.
Overall, 0.188% of the values are above 65535. However, **no value exceeds
2^24 - 1** (global maximum 6,965,746, in sa): the upper byte of every
uint32 is zero. This is a property of the source at 30 s, not of the
recipe. Most values are small: about 51% are exactly 1 (river sources and
ridge cells).

Scope: there are only six samples, because the source has no finer natural
record than one continental GeoTIFF per region. Each sample has tens of
millions of values. The recipe does not tile or shard the rasters.

Zip SHA-256 (recorded by `download.sh` in `download_plan.tsv` and pinned in
the manifest): af `7235c1c2…5368`, as `ff2546d4…0683`, au `de11464d…68af`,
eu `8602b279…e382`, na `2a4942c0…5fbb`, sa `141d51f7…ba71`.

Sample SHA-256: af `40f9fc54…3d16`, as `29350a7c…4dae`, au `1fcd587e…bf87`,
eu `037f2aa9…b65c`, na `572aa07b…0ba3`, sa `cdb0e8f3…bf59` (full values are
in `samples.jsonl`).

## Files

- `download.sh`, `build.sh`, `verify.sh`: the script contract. Logs go to
  `.data/logs/<id>/`.
- `scripts/hydroacc.py`: pins, the LZW codec, the TIFF parser, the region
  decoder, the self-test, check-zip and build.
- `scripts/verify_hydroacc.py`: the independent decoder and the verification.
- `discover.sh`, `scripts/probe_layout.py`: how the pins were resolved, using
  HEAD and small range GETs only.
