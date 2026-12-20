# NASA FIRMS MODIS per-detection Fire Radiative Power (float32)

One primary series, `modis_fire_radiative_power_mw_f32`: the `frp` column
(pixel-integrated fire radiative power, MW) of every MODIS Terra/Aqua
active-fire detection in a FIRMS country-year CSV. Values stay in archive row
order (acquisition date/time), with one sample per country-year.

## Source

- Portal: <https://firms.modaps.eosdis.nasa.gov/country/> ("Country Yearly
  Summary", which the page says is based on Standard Processing (SP)).
- Files: `https://firms.modaps.eosdis.nasa.gov/data/country/zips/modis_<yyyy>_all_countries.zip`
  for 2001-2017. That is 17 zips, 1,345,324,020 bytes in total. Each zip holds
  `modis/<yyyy>/modis_<yyyy>_<Country>.csv` for about 200 countries, plus
  `AttributesReadme.txt`.
- File inventory: `https://firms.modaps.eosdis.nasa.gov/data/country/yearly_summary_files.txt`
  (CSV of filename, size and updated time). The data directory has no HTML index.
- Pinning: `scripts/resources.tsv` gives, for each year, the zip byte size, the
  MD5 (equal to the server ETag), the central-directory entry count, the CSV
  member count and the total uncompressed CSV bytes. These were read from tail
  range-GETs of every zip on 2026-12-19. For one object
  (`modis_2001_Canada.csv`) the ETag was checked against the MD5 of the
  downloaded file.

### Version block

FIRMS writes a per-row `version` string. Head and tail probes of the Brazil and
Australia CSVs for every year found:

| years | version |
|---|---|
| 2000 (Nov-Dec only) - 2017 | `6.2` |
| 2018 - 2022 | `6.03` |
| 2023 - 2025 | `61.03` |

The recipe pins the contiguous block of complete years 2001-2017, all
`6.2`. Those head/tail probes covered only large members: the full 2001 zip
also contains two small members, Morocco (101 rows) and Somalia (222 rows),
whose rows all carry `6.03` (apparently reprocessed). The version policy is
therefore per member: every row of a member must carry the same version as
its first row (a mix is fatal), only members whose version is `6.2` are
emitted, and members with any other well-formed version are excluded whole.
Excluded members are listed in `filtered/<id>/ingest_stats.json` and in the
verify log. None of these strings has an NRT/RT/URT suffix, so by the
FIRMS attribute documentation they are standard-processing (MCD14ML) rows.
FIRMS does not document what the numeric part of `6.2` means. The FAQ says the
MCD14ML collection served now is 6.1, which differs from Collection 6 only in
Level-1B calibration, not in the fire algorithm. The dataset id says "c61"
after the scout card, but the exact collection label of the `6.2` rows is not
something this recipe can verify independently.

Notes on scope: Terra alone covers 2001 to mid-2002, after which Aqua is added.
Both satellites carry the same MODIS instrument and the same MOD14/MYD14
algorithm. Rows of every hotspot `type` are kept (0 vegetation fire, 1
volcano, 2 other static land source, 3 offshore), because they come from the
same detection process. Type 0 dominates.

## Sample definition

- Natural record: one country-year CSV member.
- Row floor: a member is emitted only if it has at least **5,000** detection
  rows (`ROW_FLOOR` in `build_frp.py` and `verify_frp.py`). Members below the
  floor are still fully validated, and each year's list of them goes to
  `filtered/<id>/ingest_stats.json`.
- Realized scope: 1,109 samples (50-70 per year), 74,696,618 values,
  298,786,472 bytes of float32, median 33,258 values per sample. Morocco and
  Somalia carry `6.03` in every year and are excluded whole each year (34
  member-years, all below the floor except Somalia 2003 at 1,692 rows, which
  is also below it).

## Conversion

The `frp` text must match `^(0|[1-9][0-9]*)(\.[0-9])?$` (some rows print
`36`, others `36.5`), or the same with a leading `-` and a nonzero magnitude.
The full 2001-2017 build found exactly 4 negative values in the emitted
members (Brazil 2007 `-21`, Russian_Federation 2012 `-21.8`, Australia 2013
`-0.9`, United_States 2013 `-59.2`). MODIS FRP is background-subtracted, so
these are rare retrieval artifacts. They are kept verbatim rather than
dropped, counted per sample as `negative_count` in the index, and listed in
`ingest_stats.json`. Negative zero is rejected. It is parsed with `float()` and stored as binary32 via
`array('f')` (round to nearest), as raw little-endian in file order. Nothing
is scaled, sorted or dropped.

Why float32: the values are decimal text with one decimal place, ranging from
0 to more than 7,000 MW. Only about 20% of them round-trip through binary16
(measured on Canada 2001), and x10 integers would mostly leave the upper u32
bytes empty.

## Validation

- `download.sh`: uses `curl -C -` with stall detection (no `--max-time`), then
  checks the exact size and MD5. `scripts/validate_zip.py` then checks the
  central-directory counts, the member name pattern, the CRC of every member,
  the exact 15-column MODIS header of every member, and that the first row of
  every member reads instrument `MODIS`, a well-formed `<n>.<n>` version and
  the right year, with at least half of the members at `6.2`. Country names
  may contain hyphens (`Guinea-Bissau`, `Timor-Leste`).
  Validated zips get a `.validated` marker so re-runs resume or skip. Local
  SHA-256 digests go to `SHA256SUMS.local`.
- `build.sh`: works from local files only. Any invalid row in any member stops
  the build: wrong field count, a version that differs from the member's
  first-row version, instrument other than
  MODIS, satellite other than Terra/Aqua, a date outside the year, a type
  outside 0-3, or frp text off the lattice.
- `verify.sh`: re-derives every sample independently. It splits lines by hand,
  parses frp as integer tenths, and packs `tenths/10` as `<f`. It requires byte
  equality, exactly the set of qualifying members, finite 0.1-lattice stored
  values, the per-sample negative count (at most 100 in total), non-constant series, unique payloads, index
  min/max equal to the stored float32 values, the repository floors, and the
  manifest counts.

## License

CC0-1.0 through NASA Earthdata Data Use Guidance (data from NASA-led missions
are CC0 unless marked otherwise). FIRMS marks no restriction. It promotes
"full and open sharing" and asks redistributors to cite FIRMS and link the
disclaimer. The acknowledgment text is in `manifest.toml`.

## Running

```bash
bash staging/nasa_firms_modis_c61_country_fire_radiative_power_f32/download.sh   # ~1.35 GB
bash staging/nasa_firms_modis_c61_country_fire_radiative_power_f32/build.sh
bash staging/nasa_firms_modis_c61_country_fire_radiative_power_f32/verify.sh
```
