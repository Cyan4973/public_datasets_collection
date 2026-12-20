# mpc_modis_mod11a2_lst_day_u16

Terra MODIS **MOD11A2 Collection 6.1** 8-day, 1 km **daytime land surface
temperature** (`LST_Day_1km`). The data are native uint16 DN on a 0.02 K
lattice (K = DN × 0.02), and DN 0 means no clear-sky retrieval. Each
1200 × 1200 sinusoidal tile-composite is one sample, stored unchanged as raw
little-endian uint16.

## Scope

- **Product:** MOD11A2.061, Terra only. Aqua `MYD11A2` shares the
  Planetary Computer STAC collection and is excluded by id prefix.
- **Layer:** `LST_Day_1km` only. LST_Night, QC, emissivity, view-angle,
  view-time and clear-sky-count layers are never fetched.
- **Composites:** 2023, eight start days about 48 days apart:
  DOY 009, 049, 097, 145, 193, 241, 289, 337.
  - The mirror has no `MOD11A2.A2023001` item, so the winter slot uses
    DOY 009.
- **Tiles:** 18 land-dominant tiles across climate zones:

| Region | Tiles |
|---|---|
| US Southwest desert, Great Plains, Corn Belt | h09v05, h10v04, h10v05, h11v04 |
| Chaco and Pampas | h12v11, h12v12 |
| Pannonian basin and Balkans, Russian plain, Volga steppe | h19v04, h20v03, h21v04 |
| Sahel, Sahara, Sudan | h18v07, h19v06, h21v07 |
| Kazakhstan, Afghanistan, Gangetic plain, Tibet | h22v04, h24v05, h25v06, h26v05 |
| Kalahari, inland Queensland | h20v11, h30v11 |

- **Selection:** 18 × 8 = 144 candidates, filtered before download by
  `est_fill <= 0.30`, which leaves **139 samples**.
  - `est_fill` = the zero share of the 300×300 overview plus the header's
    `QAPERCENTCLOUDCOVER` / 100. The overview share is mostly sea fill.
  - The overview alone undercounts scattered cloud: GDAL averages 4×4 blocks
    and skips nodata.
  - On 12 fully decoded composites, `est_fill` matched the exact zero share
    within about 0.03. Examples: 0.077 vs 0.085, 0.161 vs 0.135,
    0.300 vs 0.292, 0.188 vs 0.210.
  - The filter drops h19v04 DOY 009 and 337 (winter cloud), h20v03 DOY 289,
    h18v07 DOY 241 (monsoon) and h25v06 DOY 193 (monsoon).
- **Dropped tiles:** a first probe pass also tried h13v11, h18v04, h20v04,
  h27v05 and h29v12. Each carried 19–46% sea fill in every season, so they
  were dropped as coastal.
- **Stale STAC duplicates:** the collection holds stale duplicate items
  (newer processing timestamp) whose asset href still names the original
  blob. That affected 10 tiles at DOY 097. The probe keeps the item whose id
  matches the blob.
- **Size:** 139 × 2,880,000 B = **400,320,000 B** of primary output. The
  download is 337,835,980 B (139 COGs).

All candidates, with their sizes, MD5s, overview fill, cloud cover and
`est_fill`, are in `scripts/probe_candidates_2023.tsv`. The pinned plan is
in `sources.tsv`. `scripts/probe.py` regenerates both:
`probe.py OUT.tsv`, then `probe.py --select OUT.tsv sources.tsv`.

## Conversion

- Parse the TIFF IFD0. It must be 1200×1200, BitsPerSample 16,
  SampleFormat 1, Compression 8, Predictor 1, with 512×512 tiles and GDAL
  nodata 0.
- Inflate its 9 tiles with exact-length checks.
- Crop the edge padding (1200 = 2·512 + 176).
- Write row-major (y, x) uint16 LE. There is no rescaling, remapping or QC
  masking.
- The two overview IFDs (600 and 300) are ignored.

Fill policy:

- **Fill:** 0 (the documented `_FillValue`) stays in place.
- **Valid values:** every other value must lie in the documented
  `valid_range` 7500..65535.
- **Build and verify checks:**
  - exact fill share <= 0.50
  - at least 500 distinct valid values
  - no duplicate grids
- **Verify only:** no single value may cover >= 80% of a sample.

## License

NASA Earthdata *Data Use Guidance*: "Unless the content is marked with a use
restriction or license, data provided from a NASA-led mission are licensed as
Creative Commons Zero (CC0). While there are no restrictions on the use of
these data, data users are very strongly urged to cite the data used in their
work products."

- **CMR:** the MOD11A2.061 collection record (C2269056084-LPCLOUD) sets
  `UseConstraints.LicenseURL` to the Earthdata data use policy and adds no
  restriction.
- **Planetary Computer:** the `license` field of the STAC collection reads
  `proprietary`, with no link. Its providers are NASA LP DAAC and Microsoft.
- **Precedent:** the same evidence chain backs the accepted
  `mpc_modis_mod13a1_ndvi_i16`, `mpc_modis_mod16a3gf_annual_et_u16` and
  `mpc_modis_mod21a2_tes_emissivity_u8`.

Cite: Wan, Z., Hook, S., Hulley, G. (2021). MODIS/Terra Land Surface
Temperature/Emissivity 8-Day L3 Global 1km SIN Grid V061. NASA EOSDIS LP DAAC.
https://doi.org/10.5067/MODIS/MOD11A2.061

## Run

From the repository root:

```bash
bash staging/mpc_modis_mod11a2_lst_day_u16/download.sh   # ~338 MB, 139 COGs
bash staging/mpc_modis_mod11a2_lst_day_u16/build.sh
bash staging/mpc_modis_mod11a2_lst_day_u16/verify.sh
```

- **`download.sh`** first validates the plan: row count, byte total, item-id
  pattern, dates, URL form and `est_fill`.
  - **SAS signature:** it fetches the anonymous SAS token from
    `/api/sas/v1/token/modiseuwest/modis-061-cogs`. The token is cached in
    a mode-700 directory, refreshed every 20 minutes, and never printed.
    Retries 3–4 of a file use the per-href `/api/sas/v1/sign` endpoint.
  - **Transfers:** resumable (`curl -C -`, with stall detection).
  - **File checks:** each file must match its pinned size and Azure MD5.
    Every header is then checked for:
    - TIFF structure
    - HDF-EOS metadata: SHORTNAME, VERSIONID, platform, PARAMETERNAME,
      granule ID, tile numbers, range dates
    - SDS attributes: long_name, units K, `_FillValue` 0,
      `valid_range` 7500..65535, scale 0.02, offset 0
  - **Receipts:** SHA-256 receipts are written last.
- **`build.sh`** (`scripts/build_samples.py` + `scripts/lst_cog.py`) writes
  the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`. The index min, max and sums are
  computed from the stored uint16.
- **`verify.sh`** (`scripts/verify_samples.py`) works independently of the
  build.
  - It recomputes all statistics from the sample bytes.
  - It re-decodes every source COG with a separately written TIFF reader and
    requires byte-identical grids.
  - It checks scope and manifest totals.

## Self-tests (author phase)

The tests ran on 12 real 2023 COGs in a throwaway fake repository.

- **End-to-end:** download in cache-hit mode (with the header checks), then
  build and verify, all passed.
- **Decoder agreement:** the build decoder and the independent verify decoder
  produced byte-identical grids.
- **Rejections:**
  - wrong tile, wrong dates, and wrong granule id each failed the metadata
    check
  - a corrupted Deflate tile was rejected by both decoders
  - a truncated file was rejected
  - a one-byte tamper of a sample was caught by verify
- **Draft Strict v2 gate** on those 12 grids: verdict STRONG.
  - Production gap −12.8%.
  - Nearest family: `tcia_covid19_ny_sbu_chest_cr_u16` at fdist 0.26, not a
    clone.

## Realized statistics

From the full build on 2026-12-20 (`$DATA_DIR/filtered/<id>/ingest_stats.json`);
`verify.sh` re-derived the same numbers independently and `gate.py` passed with
no warnings.

- **Output:** 139 samples × 1,440,000 uint16 values = 200,160,000 values,
  400,320,000 bytes, in one primary series.
- **Coverage:** 18 tiles: 14 tiles × 8 composites + 3 tiles × 7 + 1 tile × 6
  = 139 (h18v07, h20v03 and h25v06 have 7; h19v04 has 6; the 5 missing
  composites failed the pre-download est_fill ≤ 0.30 filter).
- **Fill (DN 0):** 5.31% overall. Largest per sample: 23.86%
  (MOD11A2.A2023009.h20v03, winter cloud over the Russian plain), then 21.47%
  (A2023009.h11v04) and 21.04% (A2023097.h19v04). Mean per-tile fill ranges from
  0.00% (h19v06, Sahara) to 16.2% (h19v04, Pannonian basin). The most frequent
  value in any sample covers at most 23.86% of it, which is always the fill.
- **Valid DN:** 11,462..17,595 (229.2..351.9 K), well inside 7500..65535.
- **Distinct valid values per sample:** at least 903 (h30v11 DOY 145,
  Queensland winter) and at most 3,515.
- **Uniqueness:** all 139 source SHA-256 values and all 139 sample SHA-256
  values are distinct.
