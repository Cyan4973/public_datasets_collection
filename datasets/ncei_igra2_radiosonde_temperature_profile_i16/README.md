# ncei_igra2_radiosonde_temperature_profile_i16

Radiosonde ascent temperature profiles from the NOAA NCEI **Integrated Global
Radiosonde Archive v2.2 (IGRA2)**: the `TEMP` column of every reported sounding
level, in native integer tenths of a degree Celsius, stored as little-endian
`int16`. There is one sample per station period-of-record file (35 stations),
soundings in file order and levels in reported ascent order, truncated to
soundings dated up to 2025-12-31.

## Source

- Product: https://www.ncei.noaa.gov/products/weather-balloon/integrated-global-radiosonde-archive
- Files: `https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/access/data-por/<STATION>-data.txt.zip`
  (each zip holds one fixed-width ASCII member `<STATION>-data.txt`).
- Format: https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/doc/igra2-data-format.txt
- Station list: https://www.ncei.noaa.gov/data/integrated-global-radiosonde-archive/doc/igra2-station-list.txt
- License: U.S. Government work (NOAA NCEI). The ISO metadata for collection C00975
  (https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncdc:C00975/xml)
  gives only distribution- and use-liability disclaimers and this citation request:
  Durre, I.; Yin, X.; Vose, R. S.; et al. (2016) Integrated Global Radiosonde
  Archive (IGRA), Version 2. NOAA NCEI. DOI:10.7289/V5X63K0Q.

## Station selection (`stations.tsv`)

The selection has 35 stations, each with a long record (most starting in the 1940s–1950s) and an active one
(records end in 2022 or later), spread across climate zones:

- tropical (8): Koror, San Juan, Singapore, Darwin, Niamey, Manaus,
  Thiruvananthapuram, Tahiti
- subtropical / arid / Mediterranean (6): Hong Kong, New Delhi, Tucson, Giles,
  Jeddah, Algiers
- mid-latitude (13): Pittsburgh, Salt Lake City, Lindenberg, Camborne, Payerne,
  Tateno, Beijing, Novosibirsk, Perth, Invercargill, Cape Town, Ezeiza, Puerto Montt
- polar / subpolar / Antarctic (8): Barrow, Alert, Sodankylä, Yakutsk,
  Danmarkshavn, Macquarie Island, Casey, McMurdo

Sizes come from the data-por listing of 2026-12-12 (1,667,055,362 bytes in
total). The listing and station list were resolved on 2026-12-16.

## Decode and policy

- Header lines start with `#`. The header YEAR is in cols 14-17 and NUMLEV in cols 33-36. Exactly NUMLEV
  level records follow each header.
- Truncation: soundings with header YEAR > 2025 are skipped, so the output is
  stable while NCEI keeps appending new soundings to the daily-regenerated zips.
- TEMP is in cols 23-27 (Python `[22:27]`). `-9999` (missing, e.g. wind-only levels)
  and `-8888` (removed by IGRA QA) are dropped.
- TFLAG (col 28) policy: every non-sentinel TEMP is kept whatever its flag (blank / `A` /
  `B`). The flag only records which tier of the climatology check was applied, and IGRA
  replaces values that fail QA with `-8888`. Any other flag character is fatal.
- PRESS, GPH, RH, DPDP, WDIR and WSPD are not emitted. They are different
  quantities.
- Auxiliary `igra2_sounding_temperature_count_u16`: the number of temperatures each
  kept sounding contributed. It preserves sounding boundaries.

## Reproducibility

NCEI regenerates every data-por zip daily, so whole-file checksums cannot be
pinned. `download.sh` validates each zip semantically: minimum size, member name,
header and level-record shape, and a CRC check of the whole member. That check also catches
a resumed `.part` that spans two regenerations. It records the size, SHA-256 and
Last-Modified of each fetched file. `pins.tsv` pins, for each station, the number of soundings with
temperatures, the number of values and the SHA-256 of the truncated int16 output. If
NCEI revises pre-2026 data, verify fails and names the station. `pins.tsv` was
created from `filtered/<id>/pins.candidate.tsv` after the first build (2026-12-16, zips
Last-Modified 2026-12-16).

## Scripts

- `download.sh`: resumable curl (`-C -`, `--speed-limit/--speed-time`, no
  `--max-time`) into `.part` files, validated by `scripts/igra_check.py`.
- `build.sh`: `scripts/igra2.py build` (a text decoder) writes the samples,
  `index/<id>/samples.jsonl`, `filtered/<id>/station_stats.jsonl` and
  `filtered/<id>/pins.candidate.tsv`.
- `verify.sh`: `scripts/igra2.py verify` re-derives every sample with an
  independent byte-level decoder and compares the bytes. It also checks the pins, index
  fields, manifest totals, floors and per-station non-degeneracy.

## Realized output (build of 2026-12-16)

- Primary: 35 samples, 65,773,084 int16 values (131,546,168 bytes). Per-station counts run
  from 766,881 (Casey) to 3,562,010 (Lindenberg); the median is 1,553,153. Values range from
  -999 to 516 tenths of a degree C, and 0 values fall outside [-1000, 650].
- Auxiliary: 35 samples, 3,353,332 bytes.
- Thiruvananthapuram (INM00043371) has 93 values below -95.0 °C, including two at -99.9 °C.
  They are not sentinels: IGRA uses -9999 and -8888. They passed IGRA QA and are kept as
  published (cold tropical tropopause, possibly instrument extremes).
- Some records end before the 2025 cutoff: Ezeiza (ARM00087576) in 2022-04, Darwin
  (ASM00094120) in 2025-11, Niamey in 2025-11 and Cape Town in 2025-12-27.
- Breadth (`tools/autocollect/zlsim.py gate`): verdict OK. The nearest family is CHB-MIT EEG at
  fdist 0.387. No GHCN-Daily or ISD-Lite family appears among the nearest neighbours.
