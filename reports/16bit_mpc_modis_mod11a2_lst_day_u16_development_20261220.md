# Terra MODIS MOD11A2 daytime land surface temperature uint16 development

## Outcome

Accepted `mpc_modis_mod11a2_lst_day_u16`. It collects complete Terra MOD11A2
Collection 6.1 8-day 1 km daytime land surface temperature (`LST_Day_1km`)
grids as source-native uint16. Each 1200×1200 sinusoidal tile-composite is one
sample.

This is the corpus's first retrieved land surface temperature product. The
nearest existing families differ in kind:
- **Same archive:** MOD13A1 NDVI int16, MOD16A3GF ET uint16 and MOD21A2 TES
  emissivity uint8 are different products and quantities.
- **16-bit thermal families:** ASTER L1T TIR radiance, GOES-18 ABI C13
  brightness-temperature codes, ATMS microwave brightness temperature and FLIR
  scene temperature are at-sensor or brightness quantities, not a
  split-window LST retrieval.

## Source and rights

- **Source:** Planetary Computer STAC collection `modis-11A2-061`. The COGs
  live in `modiseuwest.blob.core.windows.net/modis-061-cogs/MOD11A2/`. Only
  items with the `MOD11A2.` prefix are used; Aqua `MYD11A2` is excluded.
- **Access:** an anonymous, short-lived, read-only SAS signature fetched at
  run time. No account and no key. The signature is never pinned or logged.
- **Pinned scope:** 139 exact item IDs with processing timestamps, each with
  its byte size and Azure `x-ms-blob-content-md5`, in `sources.tsv`. The
  download totals 337,835,980 bytes. SHA-256 receipts are written at download
  time.
- **License:** CC0 1.0, from NASA Earthdata *Data Use Guidance*: "Unless the
  content is marked with a use restriction or license, data provided from a
  NASA-led mission are licensed as Creative Commons Zero (CC0)."
- **Supporting evidence:**
  - The CMR record C2269056084-LPCLOUD shows MOD11A2 061, platform Terra,
    `UseConstraints.LicenseURL` pointing to the Earthdata data use policy, and
    AccessConstraints "None".
  - The STAC providers list NASA LP DAAC as licensor and producer. The STAC
    license field reads `proprietary` with no link.
  - The same evidence chain was accepted for MOD13A1, MOD16A3GF and MOD21A2.
- **Citation:** Wan, Hook, Hulley (2021), doi:10.5067/MODIS/MOD11A2.061.

## Shape and conversion

- **Natural record:** one MOD11A2 tile × one 8-day composite, holding the
  `LST_Day_1km` layer at 1200×1200 = 1,440,000 values.
- **Source decoding:** IFD0 of the COG is a little-endian TIFF: uint16,
  SampleFormat 1, Deflate, predictor 1, 512×512 tiles, GDAL nodata 0. The
  recipe inflates the 9 tiles with exact-length checks and crops the edge
  padding (1200 = 2·512 + 176).
- **Output:** row-major (y, x) uint16 LE, with no rescaling, masking or
  remapping. The overview IFDs are ignored.
- **Header checks:** download.sh checks the HDF-EOS and SDS metadata of every
  file: SHORTNAME MOD11A2, VERSIONID 61, Terra, granule ID, tile numbers,
  range dates, units K, `_FillValue` 0, `valid_range` 7500..65535, scale 0.02,
  offset 0.
- **Fill policy:** 0 is kept in place. Every other value must lie in
  7500..65535. Build and verify both enforce:
  - fill share ≤ 0.50
  - at least 500 distinct valid values
  - no duplicate grids
  - verify only: no single value may cover ≥ 80% of a sample
- **Selection:** 18 land-dominant tiles × 8 composites (DOY 009, 049, 097,
  145, 193, 241, 289, 337 of 2023) give 144 candidates. A pre-download filter
  keeps a candidate when `est_fill` ≤ 0.30, where `est_fill` = the zero share
  of the 300×300 overview + `QAPERCENTCLOUDCOVER`/100.
  - The filter drops h18v07/241, h19v04/009, h19v04/337, h20v03/289 and
    h25v06/193.
  - Five coastal tiles carried 19–46% sea fill in every season and were
    dropped earlier.

## Accepted output

- **Samples:** 139. Tiles: 18 (14 with 8 composites, 3 with 7, 1 with 6).
- **Primary values:** 200,160,000 uint16, in one primary series.
- **Primary bytes:** 400,320,000. Every sample is 2,880,000 bytes
  (1,440,000 values).
- **Fill (DN 0):** 5.31% overall. Maximum per sample: 23.86%
  (MOD11A2.A2023009.h20v03). Mean per-tile fill ranges from 0.00% (h19v06)
  to 16.2% (h19v04).
- **Valid DN:** 11,462..17,595 (229.2–351.9 K).
- **Distinct valid values per sample:** 903..3,515.
- **Uniqueness:** all 139 source SHA-256 values and all 139 sample SHA-256
  values are distinct.
- **Strict v2 (driver):** STRONG. best_bf 2.726, top operation
  `zl.range_pack`, production gap −10.64%. The nearest family is
  `local:tcia_covid19_ny_sbu_chest_cr_u16` at fdist 0.2456 (d_bf 4.7%,
  c_top3 22.8%), which is not a clone. There are no redundant series, sibling
  clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself. It exited 0 in 18.6 s, and all 139 grids
  re-decoded byte-identical with the independent reader in
  `verify_samples.py`, which does not import `lst_cog.py`.
- **Network use:** build.sh and verify.sh read only local files. Only
  download.sh and probe.py use curl.
- **Selection rule:** applying `est_fill` ≤ 0.30 to
  `scripts/probe_candidates_2023.tsv` gives exactly the 139 item IDs in
  `sources.tsv`.
- **Secrets:** no SAS signature or other secret appears in the recipe files
  or the download, build and verify logs.
- **Bytes:** I read the raw uint16 bytes myself with stdlib `array('H')`.
  - Medians match the biome and season:

    | tile | region and season | median |
    |---|---|---|
    | h19v06 | Sahara, July | 319.5 K |
    | h12v12 | Pampas, January | 311.9 K |
    | h11v04 | Corn Belt, July | 298.2 K |
    | h30v11 | Queensland, May (winter) | 296.5 K |
    | h20v03 | Russian plain, January | 252.3 K |

  - **Tile seams:** the mean absolute difference across the tile boundaries
    (row and column 511|512, row 1023|1024) equals the difference just inside
    a tile, so tile placement and cropping are correct.
  - **Edge crop:** the cropped edge columns and rows hold real data.
  - **No near-duplicates:** for same-tile consecutive composites, 0–0.3% of
    pixels are identical and the mean absolute difference is 113–841 DN.
  - **Mode:** fill (0) is the mode in 104 samples, at most 23.86%. In the
    other 35 the mode is a valid value covering at most 0.58%.
  - **Compressibility:** the zlib-6 ratio is 1.53–1.81.
- **Rights:**
  - I read the CC0 sentence myself, both on the live Earthdata page (curl
    with a browser user agent; WebFetch got 403) and on the Wayback snapshot
    from 2026-12-13.
  - I fetched CMR C2269056084-LPCLOUD: MOD11A2 061, platform Terra, the data
    use policy as LicenseURL, AccessConstraints "None".
  - I checked the STAC providers: NASA LP DAAC is licensor.
- **Novelty:**
  - `novelty.py --url` crashes in `normalize_url` on a bracketed URL in
    another recipe. That is a tool bug, not this candidate's fault, so I ran
    it through a scratch wrapper.
  - No MOD11, MYD11 or LST_Day hits in local recipes, registry, ledger or
    downstream. The "land surface temperature" term matches only the MOD21A2
    emissivity recipe, which collects the Emis_29/31/32 bands and not LST.
  - `land_surface_temperature_raster` has 0 members.
- **README:** its realized statistics match the index exactly.
