# KNMI hourly horizontal visibility (VV code), 2011-2020, uint8

Hourly horizontal visibility at Dutch KNMI weather stations, kept as the
native 2-digit KNMI/WMO **VV code** from the KNMI climatology archive
"uurgegevens van het weer in Nederland". One sample is one station's
2011-2020 hourly file, the archive's issued unit, reduced to its VV column in
time order.

bron: KNMI. The data is published under CC0 (see License).

## Source

- Landing page: <https://www.knmi.nl/nederland-nu/klimatologie/uurgegevens>
  (one table per station with decade zips on
  `//cdn.knmi.nl/knmi/map/page/klimatologie/gegevens/uurgegevens/uurgeg_<STN>_<decade>.zip`).
- Resources used: the 50 files `uurgeg_<STN>_2011-2020.zip` (63,078,671 bytes,
  S3 Last-Modified 2022-02-01). `scripts/pinned_files.tsv` pins name, station,
  size and MD5. The MD5 values come from the S3 single-part ETag, and three
  probe downloads (229/260/311) were checked against it. `scripts/discover.py`
  re-resolves the list from the landing page, and `download.sh` stops if the
  list differs from the pin.
- Each zip holds one latin-1 text file with a bilingual header, the column
  definitions and a `# STN,YYYYMMDD,   HH,   DD, ...,   VV, ...` line, then
  comma-separated, space-padded rows (one per hour, HH 1..24 UT).

KNMI defines VV in the file header as follows: 0 = less than 100 m,
1 = 100-200 m, ..., 49 = 4900-5000 m, 50 = 5-6 km, 56 = 6-7 km, ...,
79 = 29-30 km, 80 = 30-35 km, 81 = 35-40 km, ..., 89 = more than 70 km.
Codes 51-55 are unused.

## Scope and homogeneity decisions

- **Only the 2011-2020 decade.** Around 2002-2003 KNMI moved its visibility
  reporting from human observers (landmark-based, coarser values) to
  automatic forward-scatter MOR sensors. These two generation processes have
  different code distributions. The 2001-2010 decade straddles the change,
  and earlier decades are human-observed. 2011-2020 is entirely the
  automatic regime. The 2021-2030 files are regenerated daily, so they cannot
  be pinned, and they are excluded. Older decades are deliberately not used
  to raise the sample count.
- **Stations without a visibility sensor.** About a third of the stations
  (wind/coastal sites such as 229 Texelhors and 311 Hoofdplaat) publish VV
  entirely blank. A station-decade is kept only with at least 1000 VV values,
  at least 5 distinct codes and no code at 80% or more. The exclusions are
  listed in `filtered/<id>/ingest_stats.json`.
- **Blank hours are dropped.** No sentinel (it would add an artificial
  symbol) and no gap filling, so a sample is the station's reported VV hours
  concatenated in time order. The per-sample blank count is in the index
  (`rows_blank_vv_dropped`).
- Only VV is emitted. The other columns of the same files (wind, temperature,
  cloud cover N, present weather WW, ...) are not part of this recipe.
- **Realized scope.** 28 of 50 station-decades are kept, with 2,245,244
  one-byte values (26,335 to 87,672 per sample, median 87,553). The other 22
  have VV entirely blank. Stations 210, 215, 323 and 356 have partial
  coverage (station closed, opened or sensor added mid-decade). The overall
  top code is 70 (13.5%). The highest share of any code in one sample is 16.3%.
  At every station, 60-74% of codes at or above 65 fall on 65/70/75/80, in
  both halves of the decade. This is a property of the sensor/code
  processing, not a mix of regimes.
- **Caveat (from the KNMI file header).** Station relocations and changes
  in observation technique make these hourly series potentially
  inhomogeneous ("mogelijk inhomogeen"). They are not suitable for trend
  analysis. The unit, the code lattice and the hourly cadence do not change.

## Conversion

`scripts/vv.py`: decode the zip member as latin-1, find the single `# STN,`
header line, take the `VV` column **by name**, strip whitespace, then:

- blank: dropped
- integer in 0..50 or 56..89: written as one uint8
- other 1-2 digit integer (51..55 or 90..99, off the code lattice): dropped
  and counted in the index (`rows_invalid_vv_dropped`), at most 3 per
  station-decade, otherwise fatal. The 2011-2020 files contain exactly five
  such values among about 2.25M codes: `51` at 267 (2015-05-31 14h),
  279 (2018-10-25 22h), 290 (2018-01-22 10h) and 370 (2015-02-10 04h), each
  between neighbouring codes near 50/56, and `98` at 269 (2020-04-02 08h)
  between 66 and 68. They are treated as missing observations and never
  remapped to a neighbouring code.
- anything else (non-digit, more than 2 digits): fatal

Other fatal conditions: rows whose field count differs from the header, a
foreign station id, or (date, hour) that is not strictly increasing.

Output: `samples/<id>/visibility_vv_code_u8/station_<STN>_2011-2020.bin`, plus
`index/<id>/samples.jsonl` with station name, first/last kept hour, blank
count, min/max, distinct codes and top-code share.

`scripts/verify_vv.py` re-derives every sample independently (csv module,
integer timestamps, a lookup table of valid codes) under the same policy. It
compares bytes, sha256, blank counts, index min/max and the manifest totals,
and rejects off-lattice, constant or degenerate output.

## License

<https://www.knmi.nl/copyright>: "Tenzij anders vermeld is op de inhoud van
deze website de Creative Commons zero verklaring (CC0) van toepassing. ... U
mag de inhoud van deze website hergebruiken onder naamsvermelding "bron:
KNMI", maar u dient bij het citeren van de inhoud aan te geven dat het KNMI
niet betrokken is bij het afgeleide werk en de strekking daarvan niet
noodzakelijkerwijs onderschrijft." The page states CC0 for site content
unless noted otherwise, and the uurgegevens files carry no exception. Credit
"bron: KNMI". KNMI is not involved in, and does not endorse, derived works.

## Running

```bash
bash staging/knmi_uurgeg_hourly_visibility_vv_code_u8/download.sh   # ~63 MB
bash staging/knmi_uurgeg_hourly_visibility_vv_code_u8/build.sh
bash staging/knmi_uurgeg_hourly_visibility_vv_code_u8/verify.sh
```

All three honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/knmi_uurgeg_hourly_visibility_vv_code_u8/`.
