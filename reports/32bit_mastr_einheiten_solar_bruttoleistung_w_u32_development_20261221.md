# MaStR solar unit gross capacity (Bruttoleistung, watts) uint32 development

## Outcome

Accepted `mastr_einheiten_solar_bruttoleistung_w_u32`. It holds the gross installed capacity (`Bruttoleistung`, module peak power) of every commissioned photovoltaic generation unit (`EinheitSolar`) in the German Marktstammdatenregister, stored exactly as integer watts in little-endian `uint32`. Each sample is one commissioning-year cohort.

This is the first per-unit installed-capacity register family in the corpus. The nearest energy families are time series: PV string DC current, county hourly PV capacity factor, and plant hourly generation. This family is instead a per-entity nameplate attribute. Its values form a lattice of module count × module rating, with a heavy MW-scale tail.

## Source and rights

- Source: Bundesnetzagentur Marktstammdatenregister Gesamtdatenexport, Stichtag 2026-10-01, export version 26.1.
  - URL: `https://download.marktstammdatenregister.de/Stichtag/Gesamtdatenexport_20261001_26.1.zip`
  - Size: 3,218,297,640 bytes, 440 DEFLATE members, no zip64.
- Pins:
  - Central-directory tail (46,009 bytes): SHA-256 `7f2fa3f2aa8689b0189fed295f0d77ddb12c8c7feadf936a758c54ca05641f2d`.
  - Per-member CRC32 and sizes come from that directory.
  - Documentation zip (XSD): SHA-256 `1ee07d343075c0cdc4ae023da5b127849b43ac2bd9ae92d228d916418fdfd26a`.
- Fetched: only the 66 contiguous `EinheitenSolar_N.xml` members, by HTTP range in 64 MiB pieces, each required to return 206.
  - 1,098,733,261 bytes.
  - 22,358,148,758 bytes of UTF-16LE XML after inflation.
  - Nothing is extracted to disk.
- License: Datenlizenz Deutschland – Namensnennung – Version 2.0 (DL-DE-BY-2.0).
  - The Datendownload page lists it on the 01.10.2026 Gesamtdatenauszug entry and links to govdata.de/dl-de/by-2-0.
  - Attribution is recorded in the manifest citation and the README.
- Privacy: only integer watts and the commissioning year used as the sample key are emitted. Operator IDs, unit names, postcodes and municipalities are discarded at parse time.

## Shape and conversion

- Each `<EinheitSolar>` element must have exactly one `Bruttoleistung`, matching `[0-9]+\.[0-9]{3}`.
- `watts = int(Decimal(text) × 1000)`. This is exact, because the register resolves 1 W.
- Values are grouped by the year of `Inbetriebnahmedatum`. Members are kept in publisher order 1..66 and elements in file order.
- uint32 is the minimal lossless native width:
  - 2.46% of values exceed 65,535 W; the maximum is 162,262,200 W.
  - Every cohort's maximum is above the uint16 range.
  - float32 kW cannot keep 1 W resolution at MW scale.
- Exclusions, all counted in `ingest_stats.json`:
  - 68,565 units with no commissioning date. All have Betriebsstatus 31 (in planning), so their capacity is a plan value.
  - 3,977 units in years with fewer than 1,000 units (1900–1996, including placeholder dates).
  - 0 malformed elements and 0 zero values.
- 3,796 values below 100 W (0.06%) are kept as published. They are likely entry errors (W typed into the kW field), but they are register content.

## Accepted output

- Input: 6,535,547 `EinheitSolar` elements, all Energietraeger 2495 (solar).
- Primary samples: 30, commissioning years 1997–2026.
- Primary values: 6,463,005.
- Primary bytes: 25,852,020.
- Minimum sample: 1,478 values (1997).
- Median sample: 76,482.5 values.
- Maximum sample: 1,106,297 values (2023).
- Value range: 1 W to 162,262,200 W. 59,967 distinct values overall.
- Strict v2: OK.
  - Nearest family: `fiskeridir_landing_notes_product_weight_10g_u32`, fdist 0.178, d_bf 0.105, c_top3 0.173.
  - best_bf 3.205, top op `zl.range_pack`, gap −1.01%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, re-run by me: exit 0 in 1:56.
  - Independent ZIP walk, CRC32 check for each member, regex on raw UTF-16LE bytes, integer kW parsing.
  - All 30 samples matched byte for byte.
  - Ingest counts agreed: units 6,535,547 / nodate 68,565 / sparse 3,977 / malformed 0.
- Bytes: decoded all 30 samples with `struct`.
  - The modes are physically sensible: 600/800/2000 W balcony PV, 9.9/9.75 kW just under the EEG 10 kW threshold, and 1.1–5 kW early rooftops.
  - The largest single-value share is 17.4%.
  - Order is unsorted register order.
  - lzma compresses 2.45–3.18×.
- Raw XML spot check of member 1:
  - The field read is `Bruttoleistung`. It differs from `Nettonennleistung` in 65% of units.
  - The first six 2019 units (350730, 7540, 567920, 7425, 131760, 99540 W) equal the first six values of `inbetriebnahme_2019.bin`.
- Rights: fetched the Datendownload page myself. The DL-DE-BY-2.0 line is present on the exact 01.10.2026 export entry.
- Scripts: no credentials. build and verify use no network.
- Novelty:
  - Term search: no MaStR, Marktstammdaten or register-capacity family in `datasets/`, the registry, or downstream le-u32.
  - Breadth keys: `--type`, `--instrument` and `--archive` all return 0.
  - `novelty.py --url` crashes on another recipe's bracketed URL (a tool bug), so I checked the host by grep instead.
