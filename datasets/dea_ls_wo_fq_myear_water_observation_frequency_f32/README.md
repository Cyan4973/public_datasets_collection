# DEA Water Observations Statistics, multi-year summary (ga_ls_wo_fq_myear_3 v1.6.0): water observation frequency, float32

This recipe collects full-resolution 30 m grids of the **all-time water
observation frequency** from Geoscience Australia's Digital Earth Australia
(DEA) product **ga_ls_wo_fq_myear_3** (Water Observations Statistics, Landsat,
Collection 3, multi-year summary). For each pixel:

    frequency = count_wet / count_clear

Here `count_clear` is the number of clear (cloud- and shadow-free) Landsat
5 TM / 7 ETM+ / 8 OLI observations from 1986-01-01 to 2020-12-31 (period label
`1986--P35Y`), and `count_wet` is how many of them the WOfS classifier flagged
as water. The band is native IEEE float32. Values are exact float32 rationals
in [0, 1], with denominators of several hundred up to about 1,200 (for example
0.947368443 = 18/19, 0.0015082957 = 1/663). NaN means no clear observation,
and the product declares it as nodata. The companion `count_wet` and
`count_clear` int bands are neither downloaded nor emitted.

There is one primary series, `dea_wo_fq_myear_water_observation_frequency_f32`.
Each sample is one complete 96 km DEA Collection 3 summary tile: IFD0 of
`<tile>_frequency.tif`, 3200 x 3200 float32, GDA94 / Australian Albers
(EPSG:3577), written row-major (y, x).

## Scope

- 24 tiles, 24 samples, 245,760,000 values, **983,040,000 bytes** of primary
  output (each grid is exactly 40,960,000 bytes).
- Download: 824,182,244 bytes of COGs, plus 24 `.sha1` sidecars and 24
  `stac-item.json` files of a few kB each.
- **Why 24 tiles:** one natural record (a whole tile) is 40.96 MB decoded, and
  24 is the largest whole-tile count under the 1 GB primary cap. The recipe
  does not crop tiles.

## Selection rule (`scripts/discover.sh`, `scripts/select_plan.py`, run 2026-12-20)

The population is every `1986--P35Y` frequency key in
`derivative/ga_ls_wo_fq_myear_3/1-6-0/` (1,427 tiles), sorted by key. The
`1986--P37Y` (985 tiles) and `1987--P36Y` (52) folders sit next to P35Y in the
same x/y directories and are excluded, so every sample shares one observation
window. `screen.tsv` records the outcome and statistics for **every** key:

| step | rule | rejected |
|---|---|---|
| 1 header | every one of the 16 IFD0 800x800 tiles has >= 900,000 compressed bytes | 1,097 (`reject_min_tile_bytes`) |
| 2 NaN | <= 2% NaN in the 100x100 overview (IFD5) | 94 (`reject_overview_nan`) |
| 3 land | >= 5% of valid overview pixels < 0.05 (land present) | 188 (`reject_no_land`) |
| 4 stride | of the 48 passing keys, take positions floor(i*48/24), i = 0..23 | 24 (`pass_not_strided`) |

Why each rule is there:

- **Step 1, fill dominance.** Most inland tiles are 80–99% exact 0.0, and
  permanent-water tiles are mostly exact 1.0. The gate flags any series where
  one value holds >= 80%. The overviews cannot measure this, because they are
  **average**-resampled: in x10y31 the 100 px overview had 1.4% exact zeros
  while full resolution is about 80% zeros. Compressed tile size, read from
  the 4 KiB header, is a deterministic proxy. Calibration on 28 full-res IFD0
  tiles decoded from range requests:

  | compressed tile bytes | dominant value share (full res) |
  |---|---|
  | 50–150 k | 0.89–0.99 (0.0 or 1.0) |
  | 300 k | 0.91, 0.92 |
  | 450–600 k | 0.70–0.85 |
  | 750 k | 0.74, 0.78 |
  | 900–1,100 k | 0.54–0.73 (worst case: x16y20 tile 0, 901,274 B, 0.73) |
  | >= 1.3 M | <= 0.52 |

  (Tiles that are mostly NaN also compress small or are caught by step 2.)
- **Step 2.** In an average-resampled overview a pixel is NaN only when its
  whole 32x32 block is NaN. Missing coverage is spatially contiguous, so this
  is a good proxy.
- **Step 3.** Most tiles that pass step 1 are open sea, where every pixel is a
  cloud- and glint-limited ratio of about 0.5–0.98 over water only. The rule
  keeps tiles that contain land, so the samples are land–water mosaics
  (coastlines, estuaries, tidal flats, floodplains). It also keeps 6
  dry-dominated inland tiles, where sparse ephemeral or spurious wet
  detections give a field of tiny nonzero fractions over a large 0.0 share.
  Their overview dry share is >= 0.91.

Selected (sorted), with tile centres inverse-projected from EPSG:3577:

| tiles | centre (approx.) | setting |
|---|---|---|
| x08y27, x09y31, x12y33 | 24.9S 113.2E; 21.6S 114.7E; 20.3S 117.7E | WA coast: Shark Bay, Exmouth Gulf, Pilbara |
| x16y20, x17y19 | 31.7S 120.2E; 32.6S 121.2E | inland WA Goldfields salt-lake country |
| x20y18 | 33.7S 124.2E | WA south coast (Esperance region) |
| x17y44 | 11.1S 123.0E | Timor Sea, near Rote Island (Indonesia) |
| x25y42, x26y44, x27y44, x28y43, x29y44 | 13.2S 129.8E to 11.4S 133.3E | NT Top End coast, Van Diemen Gulf, Alligator Rivers floodplains |
| x32y17, x33y17 | 34.6S 136.7E; 34.6S 137.8E | SA Spencer Gulf / Yorke Peninsula |
| x35y38, x36y38, x37y37, x38y40 | 16.5S 138.7E to 14.6S 141.3E | Gulf of Carpentaria coast |
| x38y36, x39y38 | 18.1S 141.5E; 16.3S 142.3E | inland Gulf country / Cape York savanna |
| x40y15 | 35.9S 145.3E | Murray River / Riverina (inland) |
| x45y22 | 29.4S 149.6E | NW NSW plains (Gwydir region, inland) |
| x49y43, x50y44 | 10.9S 150.5E; 9.9S 151.2E | sea and islands off south-east Papua New Guinea |

The DEA Collection 3 grid includes some non-Australian land near its edges
(Rote Island, south-east PNG); those tiles are part of the published product.
`sources.tsv` pins the URL, size, producer SHA-1 and S3 ETag of each tile,
together with the screen statistics.

## Pipeline

1. `download.sh` makes no live listing call:
   - validates the pinned plan offline;
   - curls each tile's `.sha1` sidecar and `stac-item.json`, then the
     frequency COG with resumable transfers (`-C -`, stall-based abort);
   - checks exact size, SHA-1 (pinned, and listed by the producer's sidecar),
     the STAC item SHA-1 against the sidecar, and the STAC product, version
     1.6.0, maturity final, region code, period 1986-01-01..2020-12-31 and
     frequency asset shape [3200, 3200];
   - checks the full IFD0 layout, including the compressed byte total recorded
     at screening.
2. `build.sh` first runs the decoder self-test (`scripts/selftest_decoder.py`).
   It encodes synthetic float32 COGs with an independent TIFF TN3
   floating-point-predictor encoder, covering partial tiles, NaN, -0.0,
   subnormals and rationals, and checks that truncated files, predictor 2 and
   integer sample formats are rejected. It then runs
   `scripts/build_samples.py`:
   - parses IFD0 (BitsPerSample 32, SampleFormat 3, Compression 8,
     Predictor 3, 800x800 tiles);
   - zlib-inflates each tile and, per 3200-byte row, undoes the byte-wise
     horizontal difference (running sum mod 256);
   - de-interleaves the 4 byte planes (MSB plane first) into little-endian
     float32 and places the tiles in raster order;
   - writes `samples/<id>/<series>/<tile>.f32` and `index/<id>/samples.jsonl`.
3. `verify.sh` (`scripts/verify_samples.py`) re-decodes every COG with a
   separately written decoder (own IFD walk, modular `accumulate`, big-endian
   plane interleave plus array byteswap) and requires byte equality. It then
   re-applies the value policy and checks the index fields, min/max,
   duplicates, and the manifest count and bytes.

Authoring-time checks: both decoders agree byte for byte on a 3200x3200 COG
assembled from 16 real compressed IFD0 tiles. On 10 real tiles, 100% of the
sampled non-0/1 values were exact float32 rationals (median denominator
43–1,095).

## Realized build (2026-12-20)

24 samples, 983,040,000 bytes. Full-resolution checks over all 24 grids:

- largest grid-level dominant share: 0.546 (x17y19, exact 0.0);
- largest 800-row band dominant share: 0.591;
- coastal tiles have dominant shares of 0.016–0.31;
- largest NaN share: 0.00044;
- 21,821–151,102 distinct values per grid;
- rational-lattice share 1.0000 on every grid.

The build and verify decoders gave byte-identical output on all 24 grids.

## Missing values and value policy (same in build and verify)

- NaN is kept in place as the documented nodata. The per-sample `nan_count`
  and `nan_share` are in the index. Any sample with more than 5% NaN is
  fatal; the screen required <= 2% in the overview.
- Valid values must lie in [0, 1]. Exact 0.0 and 1.0 are ordinary values.
- Dominant value <= 0.75 of the grid, and <= 0.80 within each 800-row band.
  The 0.80 band limit keeps any window the gate samples below its 80% fill
  warning.
- At least 1,000 distinct values per grid.
- Every 997th pixel that is not NaN, 0 or 1 must, in >= 98% of cases, equal
  float32(p/q) for some q <= 4000. This is the count_wet / count_clear
  lattice; any other content means a decode error.
- No duplicate grids. Index min/max are computed from the stored float32
  values, NaN excluded.

## License

CC BY 4.0. The DEA product page says "© Commonwealth of Australia (Geoscience
Australia)" and "Released under Creative Commons Attribution 4.0
International Licence." The STAC collection `ga_ls_wo_fq_myear_3` on
explorer.dea.ga.gov.au declares `"license": "CC-BY-4.0"`. Citation: Mueller,
N. 2022. Geoscience Australia Landsat Water Observation Statistics Collection
3. Geoscience Australia, Canberra. https://dx.doi.org/10.26186/146091. Landsat
data courtesy of the USGS.

## Notes and caveats

- **Derived product.** frequency is computable from the companion integer
  count bands. It is still the product's primary published band, natively
  float32. Its values are not f16-recoverable: 1/811 needs 24-bit mantissa
  precision.
- **Selection bias, by design.** The screen excludes fill-dominated inland
  tiles and open-sea tiles, so the sample is not a uniform draw from the
  continent. The rule is mechanical and every key's outcome is in
  `screen.tsv`.
- **Regime mix within one product.** The coastal tiles mix land near 0 with
  ocean or estuary at 0.5–0.98. The 6 dry-dominated inland tiles (x16y20,
  x17y19, x38y36, x39y38, x40y15, x45y22) had worst-tile 0.0 shares of
  0.61–0.73 in the probe, plus a field of tiny fractions around 1/700 and
  river, lake and floodplain pixels. All tiles share one product, version,
  algorithm, unit and observation window.
- **Nearest families.** `jrc_global_surface_water_occurrence_u8` (integer
  percent, 8-bit, global JRC product) is the closest. On the same host,
  `dea_ls_fractional_cover_pv_npv_bs_u8` is a different product (unmixing
  percentages, uint8). No 32-bit water-frequency family exists.
