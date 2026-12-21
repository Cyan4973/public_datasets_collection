# NOAA CPC CMORPH 8 km / 30-min precipitation-rate codes, uint8: development report

## Outcome

Accepted `noaa_cpc_cmorph_8km_30min_precip_rate_codes_u8`. This is the first satellite multi-sensor precipitation estimate in the corpus, local or downstream. It holds native 1-byte CMORPH rain-rate codes from NOAA CPC's frozen legacy 8 km / 30-minute distribution. The corpus already has precipitation from radar, gauges and models, so the novelty kind is `new_source`, not a new modality.

## Source and rights

- Source: `https://ftp.cpc.ncep.noaa.gov/precip/global_CMORPH/30min_8km/`. CPC stopped feeding this legacy location on 2017-04-13; the pinned termination notice says so. It still holds 864 hourly files over 36 days: 2017-03-01..04-04 and 2017-10-02.
- Pinned objects:
  - 36 hourly files `CMORPH_8KM-30MIN_YYYYMMDDHH.Z`, 38,843,897 bytes in total, each pinned in `sources.tsv` by size, SHA-256 and Last-Modified. `sources.tsv` itself is pinned by SHA-256 `8dae590e…` in `scripts/cmorph.py`.
  - The GrADS control file `CMORPH_8km-30-minute.ctl`, SHA-256 `1750ccd7…`.
  - The termination notice, SHA-256 `1a72516e…`.
- License: U.S. Government work, public domain.
  - The NWS disclaimer (weather.gov/disclaimer) says: "The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise". CPC is an NWS/NCEP center, and nothing in the directory, the .ctl, the notice or the CMORPH description page states a restriction.
  - Attribution goes to CPC/NCEP, with the citation Joyce et al. 2004, J. Hydrometeor. 5, 487-503.

## Shape and conversion

- Each hourly `.Z` file is Unix compress (LZW). Decompressed, it must be exactly 6 x N bytes (N = 4948 x 1649 = 8,159,252): [cmorph, time, satid] for HH:00, then the same three for HH:30.
- Blocks 0 and 3 (cmorph) are written unchanged as raw uint8:
  - rows run north to south as stored, 59.96N first, by 4948 columns eastward from 0.036E;
  - code c means c x 0.2 mm/h, and 255 means undefined (kept as stored).
- The time and satid blocks are never emitted. They are only checked to prove the offsets.
- Selection: day index i takes UTC hour (7i) mod 24, so the first 24 days cover each UTC hour once.
- build.sh decodes with `gzip -dc`. verify.sh decodes with an independent pure-Python LZW decoder, self-tested against gzip on synthetic 9-16-bit, CLEAR and full-table streams.

## Accepted output

- Samples: 72 (36 files x 2 half-hours), each exactly 8,159,252 bytes
- Primary values and bytes: 587,466,144
- Per field (min / median / max):

| Statistic | Min | Median | Max |
|---|---|---|---|
| Zero share | 0.9243 | 0.9337 | 0.9447 |
| Undefined (255) share | 0.00024 | 0.00218 | 0.01324 |
| Rain share | 0.0535 | 0.0639 | 0.0726 |
| Distinct codes | 153 | 180 | 217 |
| Max rain code | 191 | 232 | 250 |

- Family: 250 distinct codes, zero share 0.9337, undefined 0.0024. 57,837 values are >= 100 (20 mm/h) and 2,724 are >= 200.
- 72 distinct SHA-256 digests.
- Strict v2 (driver): verdict OK.
  - best_bf 16.32 (`zl.delta_int`), gap_pct 6.24.
  - Nearest family is `local:ncei_hpd_v2_coop_hourly_precip_hundredths_u8`: fdist 0.394, d_bf 0.30, c_top3 0.57, not a clone.
  - No redundant series, sibling clones or interleave warnings. One fill warning, justified below.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` myself.
  - Exit 0, in 30 s.
  - All 72 fields are byte-identical to the pure-Python LZW decode.
  - Index fields and manifest totals are rechecked.
- **Local only:** build.sh, verify.sh and cmorph.py contain no curl, wget or http, and use no credentials.
- **Offsets, checked independently:** I decoded `CMORPH_8KM-30MIN_2017032417.Z` with gzip myself.
  - Blocks 0 and 3 equal the two sample files.
  - Blocks 1/4 hold 17-18 small time codes, and blocks 2/5 hold the 8 satid codes {16,17,18,118,119,151,152,255}.
  - All 25,492 (HH:00) and 25,389 (HH:30) undefined cmorph cells have satid=255 and time=255. So the kept blocks are the cmorph variable, correctly aligned.
- **Physical plausibility** (six samples spanning March and October):
  - Row stride: the rain mask agrees 0.84 between a cell and the cell NX later, vs 0.53 at NX±7.
  - Latitude profile: in March, rain peaks at 10-13% in the tropical bands and undefined cells sit in 50-60N, where snow and ice defeat passive-microwave retrievals. In October the ITCZ peak moves north and undefined cells shrink to 0.02%.
  - Rain codes decay steeply, with mean rain where nonzero about 1.6 mm/h. A spike at code 5 (1 mm/h) is native to the source.
- **Near-duplicates:** HH:00 vs HH:30 differ in about 6% of cells, essentially the whole rain area. Fields from different days differ in 12-14%.
- **Fill warning:** the 0.947 mode share is code 0, the measured no-rain rate. Missing data has its own code, 255. Precedent: the accepted `ncei_hpd_v2_coop_hourly_precip_hundredths_u8` (0.96) and `dandi_001201_link_utah_threshold_crossings_u8` (0.95).
- **Novelty:**
  - `novelty.py --url ftp.cpc.ncep.noaa.gov/precip` finds no matches.
  - `--terms` cmorph / global_CMORPH / satellite precip / imerg / gsmap / persiann / trmm hit only this candidate.
  - `--type/--instrument/--archive` returns 0/0/0.
  - The vocabulary's precipitation entries are radar (`weather_radar_precip`), gauges, a model field and a precipitation-type classification, but no satellite estimate.
- **Rights:** I read weather.gov/disclaimer and the CPC CMORPH description page myself. The rights basis matches the accepted `noaa_psl_cpc_conus_unified_daily_precip_f32` (CPC, U.S. Government public domain).
- **Caveats, not blocking:**
  - The time span is narrow (35 days of March-April 2017 plus one October day), because that is all the frozen directory holds. The diurnal cycle is fully covered.
  - The source is a leftover CPC could delete; the pins would then fail loudly.
  - The builder summary's rain-share range (5.5-7.6%) is slightly off. The README's 5.4-7.3% matches the index (0.0535-0.0726).
