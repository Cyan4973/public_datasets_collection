# Open Data BCN Bicing station availability uint8 development

## Outcome

Accepted `opendata_bcn_bicing_station_bikes_available_u8`. The recipe takes the twelve calendar-2024 monthly station_status archives that Barcelona's city council publishes for the Bicing bike-share system. It emits two native uint8 primary series with one sample per station-month: available mechanical bikes and available e-bikes.

No other local or downstream family is a per-station dock-inventory timeline. The nearest accepted families are `uci_parking_birmingham_occupancy_i16` (16-bit, 30-minute car-park occupancy from a different source) and `bike_sharing_uci` (system-wide hourly rentals and weather). Strict v2 measured the recipe as **STRONG**. The mechanical series has a production gap of -15.2%, and its nearest family is the Voyager PWS 4-bit code at fdist 0.187, not a clone. The e-bike series' nearest family is VitalDB ETCO2 at fdist 0.426.

## Source and rights

- Source: Open Data BCN CKAN package `estat-estacions-bicing` ("New Bicing stations status of Barcelona city", organization Transport)
- Files: 12 monthly `2024_MM_<Month>_BicingNou_ESTACIONS.7z` archives, 277,285,070 bytes in total, each holding one LZMA2 CSV member. Unpacked, they total 3,592,845,056 bytes.
- Pinning: `sources.tsv` records each archive's resource id, size, member name, unpacked size, member CRC32 and pack size. `download.sh` checks the 7z header CRCs, the member metadata and the pinned 15-column CSV header, then records SHA-256.
- License: CC BY 4.0. The CKAN `package_show` response gives `license_id` CC-BY-4.0 and `license_url` https://creativecommons.org/licenses/by/4.0/ for the package that contains these resources. Attribute Ajuntament de Barcelona / Open Data BCN.
- Access: public and anonymous. The data are station-level operational counts with no personal data.

## Shape and conversion

Each natural record is one station's station_status timeline within one monthly file, at a cadence of about 300 s. `build.sh` streams each member through `bsdtar -xOf`, parses it with the csv module, groups rows by `station_id` and stably sorts them by `last_updated`. Four months were published slightly out of order. Exact repeated snapshots are kept; there are 4,622 such rows in June, from 2 re-emitted snapshot times. The decimal integer columns `num_bikes_available_types.mechanical` and `num_bikes_available_types.ebike` are stored unchanged as uint8.

`num_bikes_available` is the sum of the two type columns and `num_docks_available` is capacity minus bikes, so both are excluded as redundant. Flags and timestamps are not emitted.

Missing-value policy: rows with a blank or NA station_id, count or `last_updated` are dropped from both series and counted (68 rows). Rows with a negative count are handled the same way: 7,284 e-bike values of -1 or -2, all in January to May 2024. Any other non-integer, a value above 255, or a changed header or field count stops the build. Station-months with fewer than 288 rows (10) or with both series constant (5) are skipped.

## Accepted output

| series | samples | values / bytes | range | top value share |
|---|---|---|---|---|
| `mechanical_bikes_available_u8` | 6,152 | 53,298,064 | 0-54 (55 distinct) | 0 at 31.16% |
| `ebikes_available_u8` | 6,152 | 53,298,064 | 0-51 (52 distinct) | 0 at 17.65% |

- Total primary bytes: 106,596,128
- Sample length: minimum 318 values, median 8,630, maximum 8,919
- Stations per month: 509-516. All 12 months are present.
- In 0.14-0.44% of rows per month, `num_bikes_available` does not equal mechanical + e-bike. This publisher inconsistency is counted, and the type columns are emitted unchanged.

## Judge checks

- `python3 tools/autocollect/gate.py staging/opendata_bcn_bicing_station_bikes_available_u8`: PASS with no warnings.
- `bash staging/.../verify.sh` (my own run): VERIFY OK in 1 min 47 s. It decodes all 12 archives independently in pure stdlib (raw LZMA2, CRC32 and size checked), splits rows by hand, and matches all 12,304 sample sha256 values, the manifest counts, the median, the month coverage, and dropped-row counts equal to the build's.
- `build.sh` reads only local archives. No script contains network credentials.
- Bytes: across 6 random station-months, values are step-like small counts. Mechanical has 85-99% zero deltas and e-bike has 55-82%, with steps of plus or minus 1 to 3. There are no duplicate sample hashes, and the mechanical and e-bike samples are never identical.
- Fill warning (Strict v2 per-file max 0.947): 673 of 6,152 mechanical station-months are at least 80% zeros, and the series-wide share of zero is 31.2%. In June 2024, all 58 such stations are IN_SERVICE almost all month, with capacity 14-36 and active e-bike counts (means of 1.6-6.7). These are stations genuinely empty of mechanical bikes in an e-bike-heavy 2024 fleet, not out-of-service fill. The fill is justified by the source.
- Raw June CSV: snapshot cadence median 300 s (p10 297 s, p90 303 s). Consecutive identical `last_reported` values account for only 0.4% of rows. The duplicated (station, `last_updated`) rows are all exact copies from 2 snapshot times.
- Rights: I fetched CKAN `package_show` myself. CC-BY-4.0 is declared, and all 12 resource ids and sizes equal `sources.tsv`.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries match only this candidate. The one downstream-registry "bikeshare" hit is an unrelated coordinate family.
- Strict v2: no redundant series, no sibling clones, no interleave warnings. Verdict STRONG.
