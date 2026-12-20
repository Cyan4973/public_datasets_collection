# BSH Wedel AIS rate-of-turn int8 development

## Outcome

Accepted `bsh_wedel_ais_rot_indicator_codes_i8`. It contains the ITU-R M.1371 rate-of-turn field ROT_AIS of every Class-A AIS position report (message types 1, 2 and 3) received by the AIS receiver of the BSH ship-emission measurement station at Wedel on the Elbe. There is one native int8 sample per published 2025 station-day log, in reception order.

This is the corpus's first rate-of-turn family at any width. The only other AIS material is `noaa_marinecadastre_ais_2024_01_01_f32` locally and `noaa_ais_f32` downstream. Both hold 32-bit position, SOG and COG floats and have no ROT field. Novelty kind: new quantity from a new source within a known AIS modality.

## Source and rights

- Source: BSH (Bundesamt für Seeschifffahrt und Hydrographie) GDI INSPIRE Atom download service. Series feed: `https://gdi.bsh.de/de/feed/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025-series.xml`, plus 12 monthly feeds.
- Day logs: `https://gdi.bsh.de/de/data/AIS-data-for-ship-emission-measurement-on-the-mesurementsite-Wedel-2025-MM_DD.log`. Each redirects (302) to a static file.
- 351 day logs, 2,283,492,653 bytes, each pinned by exact size, Last-Modified and static path in `scripts/pinned_files.tsv`. download.sh writes a sha256 inventory.
- 14 days were never published: 01-25/26, 03-15/16, 04-20/21/22, 05-05/06, 06-29/30 and 08-03/04/05.
- License: Datenlizenz Deutschland – Namensnennung – Version 2.0 (dl-de/by-2-0). The `<rights>` element of the series feed and every monthly feed states it, with attribution "Quelle: Bundesamt für Seeschifffahrt und Hydrographie". `validate_download.py` re-checks this text, and checks the listed day set against the pins, on every download.
- Vessel identifiers (MMSI, call sign, name) are never emitted.

## Shape and conversion

- Natural record: the publisher's station-day receiver log file. AIS messages are single-value records, so they cannot be samples themselves. This follows the accepted file-level event-stream precedents `rijdendetreinen_nl_train_departure_delay_minutes_u8` and `bts_ontime_airport_month_taxi_out_minutes_u8`.
- Line selection: read bytes, split on LF, strip one trailing CR. Keep only lines ending exactly in `[1]`, `[2]` or `[3]`.
  - A kept line must have exactly 11 fields.
  - Field 3 must fullmatch `(\d{3})\xb0?'` with a value from 0 to 255.
  - The channel/tag field and the timestamp field must match their forms, and more than 1% of reports dated another day is fatal.
  - Any violation is fatal; zero occurred.
- Output value: the printed unsigned byte is written unchanged. Read as two's complement, it is the spec's signed ROT_AIS:
  - 0 = not turning
  - ±1..±126 = (code/4.733)² deg/min, signed
  - ±127 = turning without a turn indicator
  - -128 = not available
- Nothing is scaled, filled, sorted or deduplicated. Channel A and B receptions stay interleaved as logged.
- Excluded lines: Class B [18]/[19] (constant 000 ROT placeholder), static/voyage [5]/[24], and other message types.
- Two text variants occur, with identical field semantics: 337 days CRLF with the Latin-1 0xB0 degree byte (17,425,738 reports), and 14 days LF without it (637,458 reports; 01-01..01-06 and 12-24..12-31).

## Accepted output

- Primary samples: 351, one per published 2025 day
- Primary values: 18,063,196 (int8)
- Primary bytes: 18,063,196
- Minimum sample: 1,388 values (2025-06-16, a partial log, kept as published); next smallest 1,778 (04-19), 7,058 (07-14), 9,224
- Median sample: 51,572 values
- Maximum sample: 90,074 values (2025-01-29). The README's "max 68k" is inaccurate: 22 days exceed 68.5k.
- Message types: 1 = 15,229,326; 2 = 14,524; 3 = 2,819,346
- Value shares: 0 = 55.8% (family mode), -128 = 25.4%, -127 = 3.39%, +127 = 3.13%, ±5 = 1.2% each
- 203 distinct codes. Per-day mode share 0.409–0.785; per-day -128 share 0.033–0.535
- Strict v2 breadth: STRONG. Nearest is `movebank_lotek_collar_activity_xy_u8` at fdist 0.60. best_bf 3.60 (top op `zl.sparse_num`), production gap -1.95%. No redundant series, sibling clones or fill warnings.

## Judge checks

- `tools/autocollect/gate.py`: PASS with no warnings.
- `verify.sh`, re-run by the judge: exit 0, all 351 samples byte-identical to an independent decoder. Index sha256, min/max, channel counts and manifest totals all match.
- `build.sh`: reads only `.data/downloads` with size pins. No network, no credentials.
- Bytes, with stdlib `struct` on 5 days spread over the year plus the full family histogram:
  - Codes form the expected symmetric square-root lattice with native sentinels.
  - Raw-line cross-check: printed 251/003/006 decode to -5/3/6, and 128 decodes to -128.
- Skipped lines: the 212 untagged lines are safety broadcasts, SART/EPIRB beacons and one local-GPS line. No type 1/2/3 tag appears anywhere but line end.
- Duplicates: lines identical except for the channel tag are ≤0.25% per day, including on the busiest days. The busy days reflect 101–105 vessels, not duplication.
- Advisory interleave lag 7 (ratio 0.07): a false positive. Each line contributes one field. The equality rate between values k steps apart rises smoothly from 0.417 (k=1) to 0.483 (k=7), then falls to 0.467 (k=14). That broad hump comes from many vessels' periodic reports interleaving, not from a fixed-stride tuple.
- Homogeneity:
  - LF days sit within the CRLF ranges (distinct 54–124 vs 19–144; zero share 0.42–0.63 vs 0.34–0.79). The re-issue changed formatting only.
  - Graded and ternary transponders sharing the field is inherent to the AIS standard.
- Rights: I read the dl-de/by-2-0 `<rights>` text myself in the downloaded series and monthly feeds. These feeds are the dataset's own Atom entries, whose download links are the day logs.
- Novelty:
  - novelty.py `--terms` and `--type/--instrument/--archive` returned no rate-of-turn or BSH family, locally or downstream.
  - A grep of the manifests and registry found no `bsh.de`.
  - novelty.py `--url` with a full URL crashes inside the tool on an unrelated recipe URL (Invalid IPv6 URL). The bare-host query returned no matches.
- Minor documentation inaccuracy, not blocking: the README and builder summary give a per-day maximum of about 68k reports; the real maximum is 90,074.
