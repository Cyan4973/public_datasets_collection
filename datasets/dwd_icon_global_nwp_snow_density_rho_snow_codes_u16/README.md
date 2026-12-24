# DWD ICON Global NWP Snow Density (RHO_SNOW), Native GRIB2 Codes, UInt16

This recipe collects complete global fields of the snow density `RHO_SNOW` of the Deutscher
Wetterdienst (DWD) ICON global model. RHO_SNOW is the density of the snowpack in the
model's TERRA land-surface scheme. The fields are on the 2,949,120-cell R03B07 (~13 km)
icosahedral grid.

| series | parameter | GRIB2 cat/num, surfaces | meaning | packing |
| --- | --- | --- | --- | --- |
| `rho_snow_codes_u16` | RHO_SNOW | 0/1/61, type 1 / 255 | snow density, kg/m³ | ρ = X · 2⁻⁷ kg/m³ (R = 0, E = −7, D = 0) |

Each sample is one GRIB2 message: one run at one forecast lead time. It holds the native
16-bit packed integer codes X of data template 5.42 (CCSDS), decoded losslessly and stored
as little-endian uint16 in native ICON cell order. A sample is one whole field. Fields are
not tiled, cropped or masked.

- Source: `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/RHO_SNOW/r/<run>/s/PT<hhh>H00M.grib2`
  (DWD open data server, anonymous HTTPS, nginx autoindex).
- License: CC BY 4.0. `opendata.dwd.de/README.txt` says "Access is granted without
  registration. The following terms of use apply:
  https://www.dwd.de/EN/service/legal_notice/legal_notice_node.html". That legal notice
  says: "All open spatial data and spatial data services of the DWD as well as all DWD
  services that are defined as high-value datasets (HVD) may be re-used under the
  Creative Commons licence conditions CC BY 4.0 providing the source is acknowledged."
  The accepted recipes `dwd_icon_global_nwp_significant_weather_ww_codes_u8` and
  `dwd_icon_global_nwp_convection_level_heights_codes_u16` use the same server path under
  the same terms. Attribution: Deutscher Wetterdienst.

## Rolling archive: the objects cannot be re-fetched

DWD keeps only the latest four or so runs (about 24 h) of ICON output. URLs therefore
cannot be pinned in advance, and the exact objects fetched cannot be downloaded again
later. A re-run of `download.sh` on an empty data directory collects a different window
with the same layout.

`download.sh` works as follows:

1. It lists `r/` and each run's `s/` directory and saves the listings under
   `downloads/<id>/listings/`.
2. It selects the most recent complete runs, at most 4 and at least 3, which must be
   consecutive 6-hourly runs. If a newer run is still being published it waits up to 2 h.
   If a run disappears mid-download (HTTP 404) it plans again.
3. It downloads with `curl -L -C -` into `.part` files, using a stall-based abort and
   requiring the listed size.
4. It fully decodes and checks every file against the pinned layout (see below). Any
   deviation deletes the file and fails the round. It then pins every file in
   `downloads/<id>/sources.tsv` with run, step, URL, size, sha256, R, E, D and code
   statistics. `build.sh` and `verify.sh` read only these files and re-check every sha256.

Target steps:

| runs | steps | fields per run |
| --- | --- | --- |
| 00 and 12 UTC | 0 … +180 h every 12 h | 16 |
| 06 and 18 UTC | 0 … +120 h every 12 h | 11 |

Four consecutive runs give 54 fields.

**Realized window (driver download, 2026-12-24 11:20–11:23 UTC):** runs 2026-12-23T12
(16 fields), 2026-12-23T18 (11), 2026-12-24T00 (16) and 2026-12-24T06 (11). That is 54
GRIB2 files and 34,384,322 bytes, the same window that was planned at authoring time.
The output is 54 × 5,898,240 = 318,504,960 bytes. Every file passed the layout check,
and its URL, size and sha256 are pinned in `downloads/<id>/sources.tsv`.

Realized statistics over all 54 fields:

- per field: 38,961–41,101 distinct codes and a no-snow (code 0) share of 0.8795–0.8803;
- the minimum non-zero code is 6400 and the maximum 51200 in every field;
- pooled: 44,761 distinct codes; code 0 is 87.98% of values, code 25600 2.15% and code
  51200 0.03%.

## Pinned layout (one packing regime)

`scripts/icon_rho_snow.py` walks the GRIB2 sections and requires every message to have:

- edition 2, discipline 0, centre 78, one message per file, and a `7777` trailer;
- grid template 3.101 with 2,949,120 points, numberOfGridUsed 26 and grid UUID
  `a27b8de618c411e4820ab5b098c6a5c0` (ICON R03B07);
- product template 4.0, category 1 and number 61 (snow density), first surface type 1
  (ground), second surface 255, and generating process 2. The reference time must equal
  the run directory and the forecast time the step;
- data template 5.42 with 2,949,120 values, nbits 16, original type 0, R bit pattern
  `0x00000000` (+0.0), E = −7, D = 0, CCSDS flags 0x0e, block size 32 and RSI 128;
- bitmap indicator 255.

All 7 probe messages had exactly this layout: steps 0, 12, 24, 48, 120 and 180 h of the
2026-12-24T00 run, and step 6 of the 2026-12-23T18 run. The scout's header probes of
other steps agree. R is the field minimum, and it is 0 because ocean cells are 0. It is
asserted, never re-based.

## Probe statistics and the dominant zero code (fill warning)

Seven fields were fully decoded during authoring (2026-12-24T00 run, plus one 18Z field):

- **Code 0 covers 87.95–88.01% of cells in every field.** This is DWD's value for "no
  snow in the cell": ocean, lakes and snow-free land. On ICON's equal-area cells, ocean
  is about 71% of the globe. In December, snow-covered land, the Antarctic ice sheet and
  Greenland together cover about 12%. The zero support is therefore a physical state of
  the field, not a fill or no-data code, and it changes with the snowline: 4.6k cells
  switch between zero and non-zero in 12 h and 8.4k in 24 h.
  - The strict v2 gate will raise a fill warning (one value at 80% or more). **This is
    accepted deliberately.** It cannot be repaired inside the recipe:
    - cropping to snow regions or masking ocean with a land-sea mask would be
      preparation, not collection;
    - dropping zero cells would leave a selector-dependent gap stream.
  - Precedent for intrinsically sparse whole fields:
    `esacci_fire_modis_grid_burned_area_f32` (98.7% true zeros, fill warning justified
    the same way).
  - Field checks enforce the policy. Code 0 must be the modal code, the snow support must
    be at least 5% of cells (zero share < 0.95), and a field needs at least 1000 distinct
    codes.
- **Snow cells (~354k per field, 12%)** hold 37.9k–41.1k distinct codes:
  - The minimum is 6400 (50 kg/m³) and the maximum 51200 (400 kg/m³) in every field.
    These look like the scheme's density limits (inferred, not documented here).
  - The mass sits between 130 and 300 kg/m³.
  - The high byte is used.
- **Plateau at code 25600 (200 kg/m³):** about 63.5k cells (2.15%) in 2,144 index runs.
  It is identical between steps (63,465 of ~63,487 cells shared at 0 h and 12 h). It is
  presumably the ice-sheet/glacier points, held at a fixed density. This is inferred from
  its stability and areal share and is not documented by DWD.
- **12 h steps are distinct.** Between +0 h and +12 h, 65.6% of snow-support cells change
  code (median |ΔX| = 320, i.e. 2.5 kg/m³; p90 = 2352). Between +0 h and +24 h, 68.4%
  change (median 617). Overall, 91–92% of all cells are identical between any two fields,
  almost entirely the zero and plateau cells. Densification and fresh snowfall make
  consecutive 12 h fields genuinely different, so 24 h spacing was not needed. The ocean
  and plateau parts are, of course, shared.

## Decoding (pure standard library)

The CCSDS 121.0-B decoder is **imported, not copied**, from the accepted WW recipe
(`datasets/dwd_icon_global_nwp_significant_weather_ww_codes_u8/scripts/aec.py`), the
same way the accepted convection-heights recipe does it. Decoding one field takes about
1 s.

`icon_rho_snow.py selftest` runs in both download and build. It covers:

- the AEC self-test: every option type, all 14 k values, and bit-flip detection;
- a field-sized synthetic RHO_SNOW message (zero runs, a 25600 plateau, density random
  walks), which must round-trip byte-exactly;
- rejection of 13 corruptions: wrong parameter number or category, R = 1.0, R = −0.0,
  E = −10, nbits 12, second surface 101, a bitmap, wrong run, wrong step, a broken
  trailer, truncation and a changed grid UUID;
- rejection of degenerate fields: < 1000 distinct codes, non-zero modal code, and a
  no-snow share ≥ 0.95.

`verify.sh` (`scripts/verify_rho_snow.py`) re-derives every sample with a separately
written section walker and the WW recipe's second AEC decoder (`verify_ww.aec_decode`),
which shares no code with `aec.py`. The two decoders gave byte-identical output on the
probe fields (+0, +120, +180 h, 18Z +6 h). `verify.sh` requires byte equality and checks:

- index fields, and R/E/D on every row;
- 3–4 consecutive 6-hourly runs with complete step lists;
- the same field policy as build;
- no duplicate fields;
- sha256 values;
- manifest totals.

Offline end-to-end test (authoring): 38 synthetic messages over three runs went through
`build.sh` and the verifier. A one-byte tamper of a sample and a wrong manifest count
were both rejected.

## Output

- `samples/<id>/rho_snow_codes_u16/<YYYYMMDDHH>_PT<hhh>.bin`: 2,949,120 uint16 codes
  each (5,898,240 bytes).
- `index/<id>/samples.jsonl`: one row per field, with run, step, R (value and hex), E, D,
  source URL and sha256, sample sha256 and code statistics.
- `filtered/<id>/field_stats.tsv`: per-field statistics and the top-10 codes.

## Novelty and nearest families

`novelty.py --terms 'snow density' RHO_SNOW rho_snow` finds no recipe, registry, or
downstream match. This is a new quantity from an archive the corpus already uses.

Nearest families:

- `dwd_icon_global_nwp_convection_level_heights_codes_u16`: same model, grid, server and
  packing template at 16 bits, but a different quantity.
  - HBAS_CON: 59% zero codes, level-snapped heights, R = −500, E = −2.
  - HTOP_DC: no zero mass, three ~13% level plateaus, E = −3.
  - RHO_SNOW: 88% zeros, a single fixed plateau, smooth densities on a 1/128 kg/m³
    lattice in 6400–51200.
  - The statistics differ. A Strict v2 clone against these series is not expected but is
    possible. The gate decides.
- `dwd_icon_global_nwp_significant_weather_ww_codes_u8`: same model, but a WMO 4677
  category code at 8 bits.
- Snow quantities elsewhere in the corpus are depth or SWE (`nsidc_snodas_masked_swe_i16`,
  DWD CDC snow depth u8, SNOTEL), plus snow grain size
  (`ccrs_modis_canada_snow_grain_size_1km_um_i16`). None is a snow density field, and
  none is a model field in icosahedral cell order.

## Caveats

- Consecutive 12 h steps of one run are correlated, and runs overlap in valid time. This
  is the natural population the server offers at any moment.
- About 88% of each sample is the zero code, and ~2% is a fixed plateau shared by all
  samples. The informative mass is about 10% of cells, roughly 16 M varying values over
  54 fields.
- Snow density evolves slowly. The window is one December day of runs, so the material
  covers a single season state.
- Strict v2 pre-check (builder run of `tools/autocollect/strict_v2.py gate`, 2026-12-24):
  verdict STRONG, no clone, no sibling series. The nearest neighbour is CMMD mammography
  u16 (fdist 0.89). The only flag is the fill warning (mode share 0.92 over the sampled
  windows).
  - Its depth-3 bruteforce ratio (best_bf ≈ 16,644) is **not representative**. That
    oracle compresses only the centred 1 MiB slice of each sample, and in ICON cell order
    this slice lies in an ocean stretch: 100% code 0 apart from one other code.
  - Whole fields compress about 10× (2026122312_PT000: zlib -9 9.9×, xz 10.8×), and none
    of the five 1 MiB windows of a field is all zeros. The fields were not reordered or
    cropped to change this (collection, not preparation).
- `sources.tsv` and the listings are created at download time and are not committed.
  They are the provenance record of the realized window.
