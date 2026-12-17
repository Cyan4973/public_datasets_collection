# Alpine swift GDL3pam bird-borne barometric pressure uint16 development

## Outcome

Accepted `movebank_alpine_swift_gdl3pam_pressure_hpa_u16`. Each sample is the ambient air pressure that a ~1.3 g Swiss Ornithological Institute GDL3pam multisensor logger recorded on a free-living Alpine swift (*Apus melba*) over a full annual cycle. That cycle covers breeding colony, trans-Saharan migration and months of continuous flight in the non-breeding season.

Nearby families measure different things:
- Station and reanalysis air pressure (`noaa_coops_air_pressure` f64, `open_meteo` f32) is fixed-site weather.
- Radiosonde ascents (`meteofrance_rs_hr_ascent_pressure_pa_i32`) are single balloon profiles.
- The sperm-whale MK10 recipe (`movebank_gulfcal_sperm_whale_mk10_dive_depth_i16`) stores water depth in metres.
- The acoustic-tag pressure ADC (`imos_atf_acoustic_tag_pressure_adc_u8`) is an 8-bit code.

None of these is animal-borne air pressure, at any width. Novelty kind is `new_quantity`: Movebank is a known source, but this quantity is new in the corpus.

## Source and rights

- Nine Movebank Data Repository packages, one per colony (Sofia, Pirasali, Tarragona, Baden, Lenzburg, Luzern, Biel, Solothurn, Lausanne).
- Handles 10255/move.1154, .1160, .1166, .1172, .1178, .1184, .1190, .1196 and .1202, published 2020-11-26. They supplement Meier et al. 2020, *J Avian Biol* 51:e02515.
- Each `<study>-barometer.csv` is pinned by size and published DSpace MD5, 684,786,944 bytes in total. Reference-data and README files are pinned by size, MD5 and SHA-256.
- License: CC0 1.0.
  - All nine DSpace items carry `dc.rights` = "CC0 1.0 Universal" and `dc.rights.uri` = http://creativecommons.org/publicdomain/zero/1.0/. check-meta re-checks this on every download and build, and a live probe of move.1202 matches.
  - Each README states: "This data file is licensed by the Creative Commons Zero (CC0 1.0) license." Its citation request is an academic norm, not a license condition.
- No personal data. The track, light-level and twilight files are not downloaded.

## Shape and conversion

- **Natural record:** one reference-data `deployment-id`, holding the complete `bar:barometric-pressure` log of one tag on one bird (about one year).
- **Selection:** only `tag-model` GDL3pam rows are kept. All 3,823,824 barometer rows belong to GDL3pam deployments. The 66 GDL1/GDL2/GDL2v2 reference deployments are light-only geolocators with no barometer rows.
- **Values:**
  - Published integer hPa is copied without scaling ("954.0" -> 954), sorted by (timestamp, event-id) and written as little-endian uint16.
  - The raw CSV has 0 non-integer values, 0 invisible rows, 0 out-of-window rows and 0 duplicate timestamps.
- **Cadence and gaps:** 30 min for the 2014-15 cohorts (58 deployments) and 15 min for the 2016 cohort (89 deployments). The 8 gaps longer than 1800 s are recorded in the index and not filled.
- **Plausibility filter:**
  - Integral values outside 450..1100 hPa are dropped, never clamped: 343 rows across 5 deployments, each under 0.4%.
  - In the raw data these are 327 × "-2.0" (an undocumented sensor-failure code that appears in runs) and 16 transients between 0 and 321 hPa next to those runs.
  - The raw distribution has no values at all between 322 and 517 hPa, so the 450 bound sits inside a natural gap.
- **Exclusions:** 4 GDL3pam deployments with no barometer rows are logged: baden F62019_12MT, F62050_12RR and F60358_12TY, and lenzburg F47135_12RK.

## Accepted output

| Item | Value |
|---|---|
| Series | `gdl3pam_barometric_pressure_hpa_u16` (primary, native_numeric) |
| Primary samples | 147 (sofia 27, pirasali 32, tarragona 16, baden 24, lenzburg 22, luzern 8, biel 7, solothurn 9, lausanne 2) |
| Primary values | 3,823,481 |
| Primary bytes | 7,646,962 |
| Values per sample | min 11,809, median 24,289, max 50,995 |
| Value range | 518..1064 hPa (global 1% / 50% / 99%: 752 / 933 / 1017) |
| Distinct values per sample | 277..408 |
| Mode share per sample | 0.011..0.054 (no fill flags) |
| Zero-delta share per sample | 0.07..0.51 |
| Time span | 2014-07-03T00:00Z..2018-01-23T04:30Z |
| Aggregate decoded SHA-256 (index order) | `19f4e8761b4aeb979a47d491a0d848c963d6de11ff7f4846b0a01a7450ad4dc0` |

Strict v2 verdict is OK. The nearest family is `local:bike_sharing_uci:bike_casual` at fdist 0.2755 (d_bf 0.27%), gap_pct is 5.49, and there are no redundant, sibling, fill or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh`, which independently re-parses all 3,823,824 rows (0 malformed) and re-derives every byte, index field and manifest total. `build.sh` and `verify.sh` contain no network calls or credentials.
- **Bytes:** I decoded all 147 samples with `struct`.
  - Index min/max match and all sha256 values are unique.
  - The ~1.1% of steps with |delta| >= 100 hPa are spread across the whole annual cycle, consistent with flight ascent and descent.
  - Only 4 deployments go above 1045 hPa (69 values).
- **Re-derivation:** my own `csv` parse with the 450..1100 filter, grouped by (tag, individual) and sorted by timestamp, matched all 17 Lausanne, Luzern and Biel samples byte for byte.
- **Drop policy:** my raw-CSV scan confirmed the 327 "-2.0" rows, the 16 low transients and the empty 322..517 gap.
- **Near-duplicates:** co-located cohort birds agree on at most 40% of aligned values (shared colony weather), and compressing a pair together gains nothing.
- **Homogeneity:** the 15-min and 30-min cohorts overlap heavily in delta entropy (medians 5.60 vs 6.11 bits), zero-delta share and zlib ratio, so they are one regime, not two bundled ones.
- **Rights:** CC0 confirmed in all nine item.json files, in the README Terms of Use, and by a live API probe.
- **Novelty:**
  - Term search, `--type`, `--instrument` and `--vocabulary` show no animal-borne air-pressure family locally or downstream.
  - URL overlap is only the shared Movebank host.
  - `novelty.py --url` crashes on the existing accepted recipe `exomol_trans_einstein_a_f32` (URL `https://www.exomol.com${links[0]}`), not on this candidate. I worked around it with a safe-parse wrapper.
- **Cosmetic, not blocking:** the manifest description says "2014-2017", but one deployment window runs to 2018-01-23.
