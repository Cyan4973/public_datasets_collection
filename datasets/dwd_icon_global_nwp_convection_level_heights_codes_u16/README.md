# DWD ICON Global NWP Convection-Level Heights (HTOP_DC, HBAS_CON), Native GRIB2 Codes, UInt16

This recipe collects complete global fields of two convection diagnostics of the Deutscher
Wetterdienst (DWD) ICON global model, on the 2,949,120-cell R03B07 (~13 km) icosahedral
grid:

| series | parameter | GRIB2 cat/num, surfaces | meaning | packing |
| --- | --- | --- | --- | --- |
| `htop_dc_codes_u16` | HTOP_DC | 6/196, type 3 / 101 | height above MSL of the top of dry convection | Y = R + X/8 m, R = modal per-field minimum |
| `hbas_con_codes_u16` | HBAS_CON | 6/26, type 2 / 101 | height above MSL of the convective cloud base | Y = -500 + X/4 m |

Each sample is one GRIB2 message: one run at one forecast lead time. It holds the native
16-bit packed integer codes X of data template 5.42 (CCSDS), decoded losslessly and
stored as little-endian uint16 in native ICON cell order.

Both quantities are diagnosed on the model's discrete half-level heights. A field is
therefore a mosaic of a few dominant level values with terrain-following variation over
land. This regime differs from both smooth state fields and simply sparse fields.

- Source: `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/<PARAM>/r/<run>/s/PT<hhh>H00M.grib2`
  (DWD open data server, anonymous HTTPS, nginx autoindex).
- License: CC BY 4.0. `opendata.dwd.de/README.txt` (re-read 2026-12-23) says "Access is
  granted without registration. The following terms of use apply:
  https://www.dwd.de/EN/service/legal_notice/legal_notice_node.html". That legal notice
  says: "All open spatial data and spatial data services of the DWD as well as all DWD
  services that are defined as high-value datasets (HVD) may be re-used under the
  Creative Commons licence conditions CC BY 4.0 providing the source is acknowledged.
  Spatial data here includes any location-related weather and climate information offered
  for access." The accepted recipe `dwd_icon_global_nwp_significant_weather_ww_codes_u8`
  uses the same server path under the same terms. Attribution: Deutscher Wetterdienst.

## Rolling archive: the objects cannot be re-fetched

DWD keeps only the latest four or so runs (about 24 h) of ICON output. URLs therefore
cannot be pinned in advance, and the exact objects fetched cannot be downloaded again
later. A re-run of `download.sh` on an empty data directory collects a different window
with the same layout.

`download.sh` works as follows:

1. It lists `r/` and each run's `s/` directory for both parameters and saves the listings
   under `downloads/<id>/listings/`.
2. It selects the most recent runs that are complete for both parameters, at most 4 and at
   least 3. If a newer run is still being published it waits up to 2 h. If a run
   disappears mid-download (HTTP 404) it plans again.
3. **HTOP_DC lattice selection** (see below): it fetches the first 1 KiB (sections 0-6) of
   every candidate HTOP_DC file with a range request and reads R from section 5. Only the
   files whose R bit pattern equals the modal R are planned. The census goes to
   `downloads/<id>/htop_dc_header_census.tsv`.
4. It downloads with `curl -L -C -` into `.part` files, using a stall-based abort and
   requiring the listed size.
5. It fully decodes and checks every file, then pins it in `downloads/<id>/sources.tsv`
   with parameter, run, step, URL, size, sha256, R, E, D and code statistics. `build.sh`
   and `verify.sh` read only these files and re-check every sha256.

Target steps, the same for both parameters:

| runs | steps | fields per run |
| --- | --- | --- |
| 00 and 12 UTC | 0 … +180 h every 12 h | 16 |
| 06 and 18 UTC | 0 … +120 h every 12 h | 11 |

Four consecutive runs give 54 steps per parameter. Step 0 is kept: unlike WW, it uses the
same packing (HBAS_CON R/E checked in all 54 probed headers), and the probe analysis
fields look like the forecasts (HBAS_CON 57% no-convection at +0 h vs 59% at +24 h).

**Planning probe (2026-12-23, runs 2026-12-22T18 … 2026-12-23T12):**

- 54 HBAS_CON and 38 HTOP_DC files: 92 files, 322,994,266 bytes to download.
- Output: 92 × 5,898,240 = 542,638,080 bytes (HTOP_DC 224,133,120, HBAS_CON 318,504,960).

**Realized build (download 2026-12-23T11:54-11:58 PST):** the window was the same four runs
(2026-12-22T18, 2026-12-23T00/06/12). 92 files, 323,230,378 bytes on disk (including
listings and census), gave 38 HTOP_DC and 54 HBAS_CON samples, 542,638,080 bytes. The
realized HTOP_DC census equals the probe census above: all 16 rejected messages valid at
12 UTC, and the 38 kept ones split as 16 at 00 UTC, 11 at 06 UTC and 11 at 18 UTC. Series-wide
distinct codes: HTOP_DC 56,733 (top codes 2777 at 19.1%, 7024 at 13.3%, 6049 at 12.8%);
HBAS_CON 44,140 (code 0 at 59.9%, 3636 at 8.4%, 4123 at 6.6%). Per-field HBAS_CON
no-convection share 0.567-0.614. A later re-download sees a different window, and the
manifest counts must then be re-set to the realized values.

## Code lattices (homogeneity)

GRIB2 value: Y = (R + X·2^E)/10^D, with D = 0 for both parameters.

- **HBAS_CON:** R = -500.0, E = -2 in every one of the 54 probed headers (all four runs,
  steps 0-180 h). `download.sh`, `build.sh` and `verify.sh` all reject any deviation. Code
  0 (Y = -500 m) is DWD's value for "no convective cloud". It is a physical state of the
  field and is kept as is. It covers about 57-59% of cells, below the 80% fill limit.
  The other mass sits on half-level heights; for example codes 3636 (409 m) and 4123
  (530.75 m) cover 8.5% and 7% of cells.
- **HTOP_DC:** E = -3 always, but DWD's packer sets R to the per-field minimum. Probe census
  over the 54 candidate steps:

  | R (m) | messages |
  | --- | --- |
  | -347.1578 | 38 |
  | -145.0645 | 8 |
  | -178.9355 | 3 |
  | -318.6376 | 2 |
  | -139.0603, -206.7177, -114.4949 | 1 each |

  Because R moves, the same height maps to different codes in different files: 0 m is code
  2777 at R = -347.16 but code 2549 at R = -318.64. Re-basing codes locally would be a
  rule-2 remap. Instead, only messages on the **modal R** are fetched (ties go to the most
  negative R). All HTOP_DC samples therefore share one (R, E, D), and the codes map 1:1 to
  heights. `verify.sh` re-derives the mode from the census and requires the pinned set to
  be exactly the modal subset. R, E and D are also recorded per sample in `samples.jsonl`.
  Fields where no dry convection occurs equal the surface height: over the ocean that is
  0 m, the 13% code-2777/2549 plateau.

## Decoding (pure standard library)

`scripts/icon_conv.py` walks the GRIB2 sections and requires every message to have:

- edition 2, discipline 0, centre 78, one message per file, and a `7777` trailer;
- grid template 3.101 with 2,949,120 points, numberOfGridUsed 26 and grid UUID
  `a27b8de618c411e4820ab5b098c6a5c0`;
- product template 4.0 with the parameter's category, number and surface types, and
  generating process 2. The reference time must equal the run directory and the forecast
  time the step;
- data template 5.42 with 16 bits, D = 0, CCSDS flags 0x0e, block size 32 and RSI 128,
  plus the pinned or selected R and E;
- bitmap indicator 255.

The CCSDS 121.0-B decoder is **imported, not copied**, from the accepted WW recipe
(`datasets/dwd_icon_global_nwp_significant_weather_ww_codes_u8/scripts/aec.py`). That
recipe's README documents it in detail. In this recipe it decodes a 16-bit field in about
1 s.

`icon_conv.py selftest` runs in both download and build. It covers:

- the AEC self-test: every option type, all 14 k values, and bit-flip detection;
- field-sized synthetic HTOP_DC and HBAS_CON messages (plateaus, zero runs, random walks),
  which must round-trip;
- rejection of a wrong parameter, HBAS_CON R ≠ -500, a wrong E, an off-lattice HTOP_DC R,
  a wrong surface type, a bitmap, a wrong run or step, a broken trailer, truncation and a
  changed UUID;
- rejection of degenerate fields;
- the modal tie-break.

Fields are rejected when they have fewer than 1000 distinct codes, a single code on 80% or
more of cells, or (HBAS_CON) fewer than 10% convective cells.

`verify.sh` (`scripts/verify_conv.py`) re-derives every sample with a separately written
section walker. It uses the WW recipe's second AEC decoder (`verify_ww.aec_decode`), which
shares no code with `aec.py`. The two decoders agreed on the probe fields. `verify.sh`
requires byte equality and checks:

- index fields, and R/E/D per row;
- one R per series;
- the HTOP_DC census and modal selection;
- 3-4 consecutive 6-hourly runs, with complete HBAS_CON step lists;
- non-degeneracy;
- no duplicate fields;
- sha256 values;
- manifest totals.

## Output

- `samples/<id>/htop_dc_codes_u16/<YYYYMMDDHH>_PT<hhh>.bin` and
  `samples/<id>/hbas_con_codes_u16/<YYYYMMDDHH>_PT<hhh>.bin`: 2,949,120 uint16 codes each
  (5,898,240 bytes).
- `index/<id>/samples.jsonl`: one row per field, with parameter, run, step, R (value and
  hex), E, D, source URL and sha256, sample sha256 and code statistics.
- `filtered/<id>/field_stats.tsv`: per-field statistics and the top-10 codes.

## Novelty and nearest families

`novelty.py --terms HTOP_DC HBAS_CON 'convective cloud base' 'dry convection'` finds no
recipe, registry, or downstream match. Nearest families:

- `dwd_icon_global_nwp_significant_weather_ww_codes_u8`: the same model, grid and
  server, but a different parameter (a WMO 4677 categorical code) at 8 bits. Different
  files.
- `noaa_hrrr_conus_sfc_cape_grib_codes_u16`, `ecmwf_opendata_ifs_vo500_grib_u16`: 16-bit
  GRIB packed codes of continuous fields on regular CONUS/global grids (CAPE, vorticity).
  Neither is snapped to model levels nor in icosahedral cell order.
- `cloud_base_height_report` (METAR u8): observed cloud base at stations, not a model
  field.

HTOP_DC and HBAS_CON are different quantities with different statistics, so they are not
sibling clones. In the probe, HTOP_DC had no zero mass, about 39k distinct codes and three
~13% plateaus. HBAS_CON had 57-59% zero codes and about 27k distinct codes.

## Caveats

- Consecutive 12 h steps of one run are correlated, and runs overlap in valid time. This is
  the natural population the server offers at any moment.
- **HTOP_DC selection is diurnally biased.** In the probe census, all 16 non-modal
  messages had valid time 12 UTC: the 00/12 UTC runs at steps where run + step ≡ 12 UTC.
  All 38 messages valid at 00, 06 or 18 UTC were on the modal R = -347.16 m. The likely
  cause is the lowest model cell (R = -347.16 m is presumably the surface height of the
  Dead Sea depression cell): around its local afternoon it has dry convection, so the
  field minimum and with it R rise. The modal-lattice rule therefore drops valid time
  12 UTC from the HTOP_DC series, and the series covers 00/06/18 UTC valid times only.
  It still includes local daytime over Asia (06 UTC) and the Americas (18 UTC). This
  trade was made deliberately for one lattice per series. The alternative (all 54 steps
  with R recorded per sample, i.e. six code offsets in one series) was rejected as
  inhomogeneous. HBAS_CON (fixed R) covers all valid times.
- `sources.tsv`, the header census and the listings are created at download time and are
  not committed. They are the provenance record of the realized window.
