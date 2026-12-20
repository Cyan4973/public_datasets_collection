# mpc_modis_mod09a1_sur_refl_state_500m_u16

Terra MODIS **MOD09A1 Collection 6.1** 8-day, 500 m surface reflectance
**state QA word** (`sur_refl_state_500m`). Each pixel holds a native uint16
packed bit field describing the observation the composite selected: cloud
state, shadow, land/water class, aerosol, cirrus, internal
cloud/fire/snow, MOD35 snow, cloud adjacency, salt pan. 65535 is fill. Each
2400 × 2400 sinusoidal tile-composite is one sample, stored unchanged as raw
little-endian uint16. The word is **not** unpacked into per-flag series.

## Bit layout

From the file's embedded `QA bitmap index` attribute, which matches the
MOD09 C6.1 user guide. Bit 0 is the LSB.

| Bits | Field | Values |
|---|---|---|
| 0–1 | cloud state | 00 clear, 01 cloudy, 10 mixed, 11 not set (assumed clear) |
| 2 | cloud shadow | 1 yes |
| 3–5 | land/water | 000 shallow ocean, 001 land, 010 coastline/shoreline, 011 shallow inland water, 100 ephemeral water, 101 deep inland water, 110 continental/moderate ocean, 111 deep ocean |
| 6–7 | aerosol quantity | 00 climatology, 01 low, 10 average, 11 high |
| 8–9 | cirrus | 00 none, 01 small, 10 average, 11 high |
| 10 | internal cloud algorithm | 1 cloud |
| 11 | internal fire algorithm | 1 fire |
| 12 | MOD35 snow/ice | 1 yes |
| 13 | adjacent to cloud | 1 yes |
| 14 | salt pan | 1 yes |
| 15 | internal snow algorithm | 1 yes |

SDS attributes: `units = "bit field"`, `valid_range = 0, 57343`,
`_FillValue = 65535`. Typical words:

- 72: clear land, low aerosol
- 136: clear land, average aerosol
- 1033: cloudy land, internal cloud
- 36872: land, MOD35 snow and internal snow
- 8264: clear land, adjacent to cloud

## Scope

- **Product:** MOD09A1.061, Terra only. Aqua `MYD09A1` shares the
  Planetary Computer STAC collection. It is excluded by id prefix and by
  `platform == terra`.
- **Layer:** `sur_refl_state_500m` only. The reflectance bands, QC, angle
  and day-of-year layers are never fetched.
- **Composites:** 2023, four seasonal start days: DOY 017, 113, 209, 289.
  The mirror has no Terra `MOD09A1.A2023001` item.
- **Candidate tiles:** 24 land-dominant tiles on six continents. This is the
  same pool as the accepted `mpc_modis_mod13a1_ndvi_i16`, giving
  24 × 4 = 96 candidates.
- **Selection:** made before download, per candidate. A candidate is kept
  when all of these hold:
  - `PERCENTLAND >= 75`
  - `QAPERCENTMISSINGDATA <= 5`
  - overview fill `<= 0.05`
  - **primary-tile modal share `<= 0.70`**: the most common word's share
    over five full interior 512×512 primary tiles (indices 6, 8, 12, 16 and
    18 of the 5×5 tile grid, 1.31 M exact pixels)
- **Why the primary-tile estimator:** the 300×300 overview was tried first,
  but GDAL averaged the bitfield, so it understates the modal share by about
  1.5–1.8×. For example, h10v05 DOY 209 shows 0.42 in the overview against
  0.756 exact. On nine fully decoded candidates, the primary-tile estimate
  was within −0.005…+0.14 of the exact grid:

  | Candidate | Exact | Primary-tile estimate |
  |---|---|---|
  | h09v05/017 | 0.549 | 0.665 |
  | h18v07/209 | 0.612 | 0.607 |
  | h19v04/017 | 0.192 | 0.211 |
  | h10v05/209 | 0.756 | 0.751 |
  | h19v04/209 | 0.711 | 0.808 |

  The 0.70 threshold keeps every selected grid clear of the 0.80
  single-value cap.
- **Result: 48 samples on 21 tiles.**

| Tile | Region | Composites (DOY) |
|---|---|---|
| h09v05 | US Southwest | 017 |
| h10v04 | US Great Plains | 017 |
| h11v03 | Canadian prairies / boreal | 017 113 209 289 |
| h11v04 | US Corn Belt / Great Lakes | 209 |
| h11v09 | western Amazon | 017 113 209 289 |
| h12v10 | Bolivia / Mato Grosso | 017 289 |
| h12v11 | Chaco | 289 |
| h13v10 | Brazilian cerrado | 017 |
| h18v07 | Sahel (Niger/Mali) | 209 |
| h19v04 | Central Europe | 017 113 |
| h19v08 | Central Africa (Cameroon / CAR) | 017 113 209 289 |
| h20v03 | European Russia | 017 209 289 |
| h20v09 | Congo basin (south) | 017 113 209 289 |
| h20v11 | Kalahari | 017 |
| h21v05 | Syria / Iraq | 017 |
| h21v08 | East Africa (Uganda / Ethiopia) | 113 209 289 |
| h23v05 | Afghanistan / Turkmenistan | 017 |
| h25v04 | Mongolia | 017 |
| h25v05 | Tibet | 017 113 209 289 |
| h25v06 | Gangetic plain | 017 113 209 289 |
| h27v06 | South China | 017 113 209 289 |

- **Dropped tiles and composites:**
  - h10v05, h29v11 and h30v11 drop out entirely, because clear-land
    low-aerosol (72) dominates every composite.
  - h11v04 keeps only DOY 209, since its other composites report
    PERCENTLAND 74.
  - The filter favors cloudier, snowier and more flag-diverse composites.
    Clear-sky arid scenes are largely the single word 72.
- **Size:** 48 × 11,520,000 B = **552,960,000 B** of primary output. The
  download is 156,456,755 B (48 COGs, 1.5–5.0 MB each).

All candidates are in `scripts/probe_candidates_2023.tsv`, with sizes, MD5s,
PERCENTLAND/PERCENTCLOUDY, and overview and primary-tile statistics. The
pinned plan is in `sources.tsv`. `scripts/probe.py` regenerates both:
`probe.py OUT.tsv`, then `probe.py --select OUT.tsv sources.tsv`.

## Access

The `modiseuwest/modis-061-cogs` container needs a short-lived SAS
signature, which the Planetary Computer issues anonymously from
`/api/sas/v1/token/modiseuwest/modis-061-cogs`. No account or key is
involved. `download.sh`:

- fetches the token at run time and refreshes it every 20 minutes
- falls back to the per-href `/api/sas/v1/sign` endpoint
- never logs or pins a signature

Each COG is fetched resumably (`curl -C -` into `.part`, stall-based
abort). Its pinned size and Azure `Content-MD5` are checked, then the
TIFF/HDF-EOS headers are validated:

- structure: 2400², uint16, Deflate, Predictor 1, 512² tiles, nodata 65535,
  three overviews
- metadata: SHORTNAME, VERSIONID 61, Terra, granule id, tile, dates,
  long_name, units, `_FillValue`, `valid_range`, and the embedded bit-layout
  text

## Conversion

- Parse TIFF IFD0. It must be 2400×2400, BitsPerSample 16, SampleFormat 1,
  Compression 8, with 512×512 tiles.
- Predictor 1 is required for the pinned files. Predictor 2 (16-bit
  horizontal differencing) is implemented and self-tested so a re-encoded
  mirror fails loudly rather than silently. Any other predictor is fatal.
- Inflate the 25 tiles with exact-length and end-of-stream checks. Crop the
  TIFF padding of the last tile column and row (2400 = 4×512 + 352).
- Write the grid row-major (y, x) as little-endian uint16. There is no bit
  unpacking, remapping, masking or resampling. Overview IFDs are ignored.

Output: `samples/<id>/modis_mod09a1_sur_refl_state_500m_u16/<tile>_A2023<doy>_2400x2400.u16le.bin`.

## Missing values and checks

Build and verify apply the same policy:

- **Fill:** 65535 is kept in place. Its share must be ≤ 0.10. The probes
  saw none on these land tiles.
- **Water:** water pixels are genuine state words (water class in bits 3–5)
  and are kept.
- **Words above valid_range:** non-fill words above `valid_range` max 57343
  are kept and counted (`out_of_valid_range_count`). More than 0.1% of a
  sample is fatal.
- **Diversity:** no single word may cover ≥ 80% of a sample. A sample needs
  at least 50 distinct non-fill words.
- **Duplicates:** duplicate grids are fatal.

`verify.sh` does not import the build decoder. It:

- recomputes all statistics from the stored bytes
- re-decodes every source COG with an independent minimal TIFF reader and
  requires byte equality
- checks the totals against `manifest.toml` and `sources.tsv`

## Self-tests (author phase)

- **Synthetic TIFFs:** tiled uint16 TIFFs of 1100² and 2400² with 512²
  tiles, a non-zero padding value, and Predictor 1 and 2.
  - The build decoder reproduced the grid exactly in both cases.
  - The verify decoder reproduced it for Predictor 1 and rejected
    Predictor 2.
  - Predictor 3 and a corrupted Deflate stream were rejected.
- **Real granules:** nine full real granules decoded identically with both
  decoders. The three in-plan granules ran end to end through
  download (cache) → build → verify in a scratch tree:
  - h09v05/017: 200 distinct words, mode 72 at 0.549, 34.6% of words use
    the high byte
  - h18v07/209: 111 distinct, mode 72 at 0.612
  - h19v04/017: 416 distinct, mode 1033 at 0.192, 51% high byte

## Realized statistics

These come from the build of 2026-12-20, read from `filtered/<id>/ingest_stats.json`.

- **Output:** 48 samples on 21 tiles, 552,960,000 B, 276,480,000 uint16
  values. Every sample is a complete 2400x2400 grid of 11,520,000 B.
  All 48 sample SHA-256 values are distinct.
- **Fill (65535):** 52 pixels across the corpus, a total share of
  1.9e-7. They fall in 3 samples, with a per-sample maximum of 5.0e-6.
- **Out of valid range:** 0 non-fill words above 57343.
- **Modal-value share:** min 0.192, median 0.420, max 0.629. The cap is
  0.80. The modal word per sample is:
  - 72 (clear land, low aerosol) in 31 samples
  - 1033 (cloudy, internal cloud) in 6
  - 136 (clear land, average aerosol) in 5
  - 36872 (land, MOD35 snow + internal snow) in 4
  - 200 and 32777 in one sample each
- **Distinct words per sample:** min 89, median 174, max 416.
- **Share of words using the high byte (bits 8-15 non-zero):** min 0.001,
  median 0.368, max 0.995.
- **Cloudy or mixed share (bits 0-1 = 01/10):** min 0.014, median 0.246,
  max 0.847.
- **Land class share (bits 3-5 = 001):** min 0.746, median 0.939, max
  0.990.
- The primary-tile probe estimates minus the realized modal share ranged
  from −0.082 to +0.210. The probe mostly overestimated, so the selection
  rule was conservative: no sample's realized share is above 0.63.
- `verify.sh` re-decoded all 48 COGs with its own TIFF reader and matched
  every sample byte for byte. `tools/autocollect/gate.py` passed with no
  warnings.

## License

CC0-1.0, under NASA Earthdata Data Use Guidance ("data provided from a
NASA-led mission are licensed as Creative Commons Zero (CC0)"). Cite:
Vermote, E. (2021), MOD09A1 v061, NASA EOSDIS LP DAAC,
https://doi.org/10.5067/MODIS/MOD09A1.061. The Planetary Computer STAC
`license` field reads "proprietary" with no link, as on every MPC MODIS
collection; the NASA policy governs the data.
