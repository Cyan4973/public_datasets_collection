# Terra MODIS MOD16A3GF v061 gap-filled annual evapotranspiration (u16)

Draft recipe that collects complete, source-native `uint16` annual total
evapotranspiration (ET) grids from the Terra MODIS MOD16A3GF Collection 6.1
gap-filled yearly 500 m product (layer `ET_500m`) via the Microsoft Planetary
Computer COG mirror.

- **Natural record:** one complete 2400 × 2400 MODIS sinusoidal tile for the
  2022 annual composite (2022-01-01..2022-12-31, 463.3 m cells). Stored
  value = ET × 10 in kg/m²/yr, i.e. 0.1 mm/yr.
- **Scope:** all 51 Terra 2022 tiles that pass the pre-download
  land-dominance filter (below). That gives 51 samples of 5,760,000 values
  each, 587,520,000 bytes in total. The download is 574,132,228 bytes.
- **Homogeneity:** one product (MOD16A3GF), one sensor (Terra), one
  collection (6.1, PGE 6.1.11), one layer (`ET_500m`), one year, one scale
  (0.1), one grid, and one code block. Aqua `MYD16A3GF` (same STAC
  collection), the 8-day MOD16A2/A2GF, and the `PET`/`LE`/`PLE`/`ET_QC` layers
  are excluded. Each of those would be a separate family.

## Values and codes

The valid range is `0..65500` (the SDS `valid_range`). Realized land ET is far
lower: the calibration tile h13v02 (Alaska/Yukon boreal) spans 1825..9002,
i.e. 182–900 mm/yr. Non-terrestrial pixels carry native land-cover codes. All
of them are kept in place, as documented in the LAADS file spec
`https://ladsweb.modaps.eosdis.nasa.gov/filespec/MODIS/61/MOD16A3GF_c61`:

| code | meaning |
|---|---|
| 65535 | `_FillValue` |
| 65534 | perennial salt or water bodies (ocean, lakes) |
| 65533 | barren or sparsely vegetated (rock, tundra, desert) |
| 65532 | perennial snow or ice |
| 65531 | "permanent" wetlands / inundated marshland |
| 65530 | urban / built-up |
| 65529 | unclassified (not able to determine) |

Build and verify both enforce these rules:

- Every value is in `0..65500` or is one of the codes.
- Water + fill (65534 + 65535) is ≤ 30% of a sample.
- All codes together are ≤ 60% of a sample.
- Each sample has ≥ 1000 distinct valid values.
- No two grids are duplicates.
- Verify also requires that no single value covers ≥ 80% of a sample.

Realized per-sample statistics are written to
`filtered/<id>/ingest_stats.json` and the index at build time.

### Realized output (build of 2026-12-15)

- 51 samples, 293,760,000 uint16 values, 587,520,000 bytes; gate PASS.
- Code share over all pixels: 0.1164. Breakdown: 65533 barren 0.0528,
  65534 water 0.0448, 65531 wetland 0.0114, 65530 urban 0.0033,
  65535 fill 0.0024, 65532 snow/ice 0.0017, 65529 unclassified 0 (never used
  in 2022).
- Per-sample maximums: water + fill 0.195 (h08v06), all codes 0.478. Desert
  and steppe tiles such as h22v04, h23v05, h24v04 and h25v05 have code shares
  of 0.29–0.48, almost all of it 65533 barren.
- Valid values: 26..34247 overall, 23,906 distinct; at least 2,673 distinct
  per sample.
- Value 1825 (182.5 mm/yr) acts as a floor in many tiles, boreal and
  tropical alike: in 18 tiles it is the smallest valid value, and it can cover up to about 0.7% of a
  tile's valid pixels (h27v06). Over the whole output it is 0.05% of valid
  pixels, and 9.7% of valid pixels are below it, mostly in arid tiles. The
  recipe keeps it as stored, because it is source-native algorithm output.

## Tile selection (made before download)

`scripts/probe.py` runs one STAC search, which returns 574 items for 2022,
287 of them Terra. For each Terra tile it range-reads the header and the
single-tile 300 × 300 overview. The full table is
`scripts/probe_candidates_2022.tsv`.

The overviews are **averages** of 8 × 8 blocks. Exact code matches therefore
undercount codes near coasts and desert edges. The share of overview pixels
≥ 30000 (3000 mm/yr, which no land ET reaches) is a better estimate of the
total code share. To calibrate, one full tile (h13v02) was decoded:

- exact 65534 share: 0.313
- overview exact-match 65534 share: 0.201
- overview ≥ 30000 share: 0.296

The selection rule keeps every tile that meets both conditions:

- `ov_ocean_est = (ov_65534 + ov_65535) × ov_ge30000 / ov_code_share ≤ 0.22`
  (h13v02 gives 0.292 and is excluded)
- `ov_ge30000 ≤ 0.50`

Exactly 51 tiles qualify, and all 51 are kept, ordered by (h, v):

| region (tile centers from the STAC bbox) | tiles | count |
|---|---|---|
| North America (Mexico, US, Canada, Alaska) | h08v06, h09v05, h10v04, h10v05, h11v03, h11v04, h12v02, h12v03 | 8 |
| South America (Amazon, Cerrado, Chaco, Pampas) | h10v09, h11v08, h11v09, h11v10, h12v09, h12v10, h12v11, h12v12, h13v09, h13v10 | 10 |
| Africa (Sahel to Kalahari) | h17v07, h18v07, h19v08, h19v09, h20v08, h20v09, h20v10, h20v11, h21v08, h21v09 | 10 |
| Europe and European Russia | h19v03, h19v04, h20v03 | 3 |
| Asia (Siberia, Kazakhstan, Central Asia, Tibet, India, China) | h20v02, h21v03, h22v02, h22v03, h22v04, h23v02, h23v03, h23v04, h23v05, h24v02, h24v03, h24v04, h25v05, h25v06, h26v04, h26v05, h26v06, h27v06 | 18 |
| Australia | h29v11, h30v11 | 2 |

The screener suggested about 40 tiles spread by tile id. Taking every tile
that passes the filter sizes the family to its natural population instead of
subsampling it arbitrarily: 51 tiles, still under the 1 GB cap, and the
criteria call 50+ samples desirable. The filter excludes pure-ocean/island
tiles, the Sahara/Arabia barren core, Greenland and Antarctica, and
coast-heavy tiles. The remaining code mix is dominated by 65534 (water) on
coastal and lake tiles and 65533 (barren) on Sahel/Central Asia tiles, with
small shares of the other codes.

## License

NASA Earthdata *Data Use Guidance*: "Unless the content is marked with a use
restriction or license, data provided from a NASA-led mission are licensed as
Creative Commons Zero (CC0). While there are no restrictions on the use of
these data, data users are very strongly urged to cite the data used in their
work products."

- MOD16A3GF is a NASA Terra product distributed by LP DAAC. Its CMR record
  (C2565791024-LPCLOUD) declares no `UseConstraints`.
- The Planetary Computer STAC collection lists NASA LP DAAC as producer and
  licensor. Its `license` field reads `proprietary`, with no link.
- The same evidence chain backs the accepted `mpc_modis_mod13a1_ndvi_i16`,
  `mpc_modis_mod15a2h_fpar_u8` and `modis_active_fire_mask_u8`.
- The Earthdata page returns 403 to scripted clients (a bot filter).

Cite: Running, S., Mu, Q., Zhao, M., Moreno, A. (2021). MODIS/Terra Net
Evapotranspiration Gap-Filled Yearly L4 Global 500m SIN Grid V061. NASA EOSDIS
LP DAAC. https://doi.org/10.5067/MODIS/MOD16A3GF.061

## Run

From the repository root:

```bash
bash staging/mpc_modis_mod16a3gf_annual_et_u16/download.sh   # ~574 MB, 51 COGs
bash staging/mpc_modis_mod16a3gf_annual_et_u16/build.sh
bash staging/mpc_modis_mod16a3gf_annual_et_u16/verify.sh
```

- `download.sh` fetches only the 51 URLs pinned in `sources.tsv`.
  - **SAS signature:** it fetches the anonymous, short-lived, read-only SAS
    signature from `/api/sas/v1/token/modiseuwest/modis-061-cogs`. The
    signature is cached in a mode-700 directory, refreshed every 20 minutes,
    and never printed.
  - **Transfers:** resumable (`curl -C -`, with stall detection).
  - **File checks:** each file must match its pinned size and Azure
    `x-ms-blob-content-md5`. Every header is then checked for:
    - TIFF structure
    - HDF-EOS metadata: `SHORTNAME`/`PARAMETERNAME.1` = `MOD16A3GF`,
      `VERSIONID` = `61`, platform `Terra`, granule ID, tile numbers, and
      range begin/end dates
    - the ET SDS attributes: `long_name`, `units`, `_FillValue`,
      `valid_range`, scale `0.1`
  - **Receipts:** SHA-256 receipts are written last.
- `build.sh` (`scripts/build_samples.py` + `scripts/et_cog.py`) decodes IFD0
  only, ignoring the 1200/600/300 overviews.
  - It inflates the 25 Deflate tiles with exact-length checks and crops the
    edge padding (2400 = 4 × 512 + 352).
  - It writes the unchanged uint16 grid row-major as little-endian.
  - It writes `index/<id>/samples.jsonl` (per-code counts; min, max and sums
    computed from the stored values) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_samples.py`) works independently of the build.
  - It recomputes all statistics from the sample bytes and applies the same
    policy.
  - It re-decodes every source COG with a separately written TIFF reader and
    requires byte-identical grids.
  - It checks scope and manifest totals.

## Self-tests (author phase)

The tests ran on the real h13v02 2022 COG, which is not in the selected set.

- **Decoder agreement:** the build decoder and the independent verify
  decoder produced byte-identical 2400 × 2400 grids.
- **Rejections:**
  - wrong tile, wrong granule ID, and wrong date each failed the metadata
    check
  - a truncated file was rejected
  - a corrupted Deflate tile was rejected by both decoders
- **Mini end-to-end run (fake repository, one-row plan):**
  - Build rejected the tile at the 30% ocean cap (exact share 0.3132).
  - With the cap relaxed, build and verify both passed.
  - A one-byte tamper of the sample was caught by verify.

The decode chain is the same as in the accepted `mpc_modis_mod13a1_ndvi_i16`,
which was also tested on synthetic COGs with random padding.
