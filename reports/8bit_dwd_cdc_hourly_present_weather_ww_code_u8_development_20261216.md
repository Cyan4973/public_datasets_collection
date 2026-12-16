# DWD CDC hourly present-weather ww code uint8 development

## Outcome

Accepted `dwd_cdc_hourly_present_weather_ww_code_u8`. It holds hourly present-weather codes `ww` (WMO code table 4677, 00..99) entered by human synoptic observers at German DWD and partner stations. The source is the quality-controlled `historical/` annual version of the DWD Climate Data Center `hourly/weather_phenomena` product.

This is the third family from the DWD CDC hourly tree, after `dwd_cdc_hourly_total_cloud_cover_okta_u8` and `dwd_cdc_hourly_sunshine_duration_u8`. It uses a different product directory, different files and a different quantity: a categorical-ordinal code of about 100 symbols with event persistence, not a 9-level or 61-level lattice. Nothing from those recipes is reused.

## Source and rights

- Source: `https://opendata.dwd.de/climate_environment/CDC/observations_germany/climate/hourly/weather_phenomena/historical/`
  - 303 `stundenwerte_WW_<id>_<begin>_<end>_hist.zip`, 286,748,057 bytes, all dated 10-Jun-2026, data to 2025-12-31
  - pinned by name and size in `scripts/pinned_files.tsv`
  - sha256 of every zip inventoried at download time (DWD publishes no checksums)
- Code table: `recent/Wetter_Beschreibung.txt` (sha256 `d1ea53a1…`)
  - defines `-1;Wetter wurde nicht gemeldet`, 0..99 as WMO 4677 ww and 100..199 as automatic wawa
- License: CC BY 4.0
  - `Terms_of_use.txt` (Status May 2024, sha256 `85a0a576…`): "The Creative Commons BY 4.0 - Licence "CC BY 4.0" apply."
  - The COPYRIGHT section of the dataset description PDF v24.03 (sha256 `2a1c0e05…`) states the same for this dataset.
  - Attribute Deutscher Wetterdienst.
- Data are physical observations; observers are not identified. Access is anonymous HTTPS with no credentials.

## Shape and conversion

The natural record is one station's product file `produkt_ww_stunde_*.txt` (`STATIONS_ID;MESS_DATUM;QN_8;WW;WW_Text;eor`). The WW integer is written unchanged as uint8. WW_Text is never read.

One rule selects a single observing practice for every station. A station-year qualifies when:
- its calendar year is 1992 or later;
- it has at least 8,000 product rows (hourly cadence);
- it contains no WW in 100..199 (automatic wawa; switch years are dropped whole and wawa is never remapped).

In qualifying years:
- WW 0..99 rows are kept in time order;
- WW = -1 (not reported: in this era the ww group is omitted when nothing significant happens) and -999 are dropped and counted;
- gaps are not filled;
- a duplicate `MESS_DATUM` stops the build.

A station is kept when it has at least 10,000 values, at least 10 distinct codes and no code at 80% or more.

Before 1992 every observation carried a code and "no weather" was coded 0..3. 1991 is a transition year in the former East. Storing -1 would need an arbitrary uint8 remap, so samples are the time-ordered sequence of reported codes.

## Accepted output

- Zips scanned: 303. Product rows: 66,454,975, of which:
  - 18,464,510 before 1992
  - 6,701,067 in years with fewer than 8,000 rows
  - 21,966,156 in wawa years
  - 11,318,890 WW = -1 in qualifying years
  - 63,264 in excluded stations
- Stations kept: 121. Excluded: 182 (171 with no qualifying year; 11 with 3,403-9,316 values).
- Qualifying station-years: 2,207, from 1992 to 2025. About 108 stations per year in the late 1990s, down to about 10 per year in 2022-2025.
- Primary values and bytes: 7,941,088.
- Per sample: minimum 11,022, median 63,734, maximum 151,686 values.
- All 100 codes occur. Top codes: 10 (18.9%), 61, 21, 25, 60, 2, 71, 63, 51, 1.
- Largest single-code share in a station: 0.355. Largest share of codes 0..3 in a station: 0.118.
- Aggregate decoded SHA-256 (samples concatenated in index order): `cd27c723c221a297059b3cf8adbfdd13c43683a378473b05ec68340db52329c1`
- Strict v2: STRONG. Nearest is `goldencheetah_opendata_cycling_cadence_u8` at fdist 0.538, d_bf 2.23 with `zl.range_pack` as top operation, gap_pct -14.8. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` (run by me, 2m17s): an independent csv-module re-derivation of all 121 samples matched byte for byte. It also agreed on the sha256, the index min/max and the manifest totals. `build.sh` reads only local files.
- Bytes: I checked samples from Aachen, Konstanz, Mannheim, Celle, List auf Sylt and Trollenhagen.
  - Values are 0..99 and form coherent synop sequences: fog 44-47 followed by 28, rain 60/61/63 followed by 21.
  - Mean run length 1.5-1.8; zlib-9 2.2-2.4x; xz 2.3-2.6x.
  - 121 unique sha256 values, no shared 2,000-byte heads, pairwise NCD at least 0.96.
  - Hours 00-04 UTC hold 0.20-0.26 of kept values (0.14 at two mountain stations), so no station is daytime-only.
- Homogeneity: I tallied every station-year with at least 8,000 rows and no wawa code from 1988 on.
  - Codes 0..3 make up 0.48-0.81 of reported hours in 1988-1990.
  - 1991 is mixed: 23 of 66 station-years are above 0.3.
  - From 1992 to 2025 the yearly median is 0.06-0.12, the maximum 0.169, and no station-year is above 0.3. The -1 share stays at 0.26-0.78. This confirms the builder's 1992 cut.
- Rights: I read the local Terms_of_use.txt and the COPYRIGHT section extracted from the PDF; both state CC BY 4.0. I grepped the recipe for credentials and found none.
- Novelty: `novelty.py --url/--terms` and `--type/--instrument/--archive` show no present-weather family locally, in the registry, in the ledger or downstream. The only same-archive families are the sunshine and okta recipes (different directories and quantities).
- Points I accept with eyes open:
  - Samples are reported-event sequences, not evenly spaced hourly series, because -1 is dropped.
  - 38 stations have non-contiguous qualifying years.
  - The extraction ratio is poor (287 MB of zips to 7.9 MB) because of WW_Text and the excluded eras.
  - The archive is concentrated: this is the third DWD CDC hourly family.
