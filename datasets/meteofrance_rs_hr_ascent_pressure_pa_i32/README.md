# Météo-France high-resolution radiosonde ascent pressure (Pa), int32

Pressure `p_niv` (integer Pa) at every high-resolution level (about 2 s
sampling) of operational radiosonde ascents from the Météo-France upper-air
network. One complete ascent is one sample: a little-endian int32 array in
file order, from the station surface (about 98,000-102,500 Pa) up to balloon
burst (typically a few hundred to about 2,000 Pa).

## Source and licence

- Dataset page: https://www.data.gouv.fr/datasets/radiosondages-1 (organization
  Météo-France). The API record
  `https://www.data.gouv.fr/api/1/datasets/radiosondages-1/` (checked
  2026-12-16) reports `"license": "lov2"`, i.e. Licence Ouverte / Open
  Licence 2.0 (Etalab): reuse, redistribution and commercial use are allowed
  with attribution.
- Files: the anonymous OVH S3 bucket
  `https://meteofrance.s3.sbg.io.cloud.ovh.net/data/OBS/RS/YYYY/MM/DD/<station>.<YYYYMMDDHH>.HR_complet.csv`.
  The same tree is mirrored at `https://files.data.gouv.fr/meteofrance/data/OBS/RS/`.
- Format eras seen in the bucket: years before 2017 hold small low-resolution
  `HR.csv` files. 2017-2020 hold `HR.csv` files with a short header and 6
  columns. 2021-2025 hold `HR_complet.csv` files with a full header, 9 columns
  and a `p_cis` wind-shear block. 2026 is published as JSON. This recipe uses
  one era only: **HR_complet CSV, 2022-01 to 2025-12** (four complete years).

## Stations

The recipe keeps 13 routine high-resolution stations:

- Metropolitan: 07110 Brest-Guipavas, 07145 Trappes, 07510 Bordeaux-Mérignac,
  07645 Nîmes-Courbessac, 07761 Ajaccio.
- Overseas and TAAF: 61980 Gillot (Réunion), 61998 Kerguelen, 78897 Le Raizet
  (Guadeloupe), 81405 Cayenne (Guyane), 89642 Dumont d'Urville (Antarctica),
  91592 Nouméa, 91925 Hiva-Oa, 91938 Faa'a (Tahiti).

Mangareva (91948) and Rapa (91958) are excluded. Their published profiles have
only about 150-350 levels, below the 1,000-level floor. All kept stations use
the same sonde types: WMO `rs_type` 163 and 177 both appear at Metropolitan and
overseas stations. They share the same message format and the same 10 Pa
lattice. In probe files, every main-ascent block at every station was 100%
multiples of 10. All stations are near sea level (station height 2-168 m), so
every ascent starts at about 1,000 hPa.

## Selection (discover.sh, `rs_hr.py select`)

1. List each month prefix `data/OBS/RS/YYYY/MM/` of 2022-2025 (48 pages,
   never truncated: at most about 930 keys per month). 43,468 objects were
   listed.
2. Keep keys matching `<station>.<YYYYMMDD>{00,12}.HR_complet.csv` at the
   13 stations, with size at least 120,000 bytes and a single-part MD5 ETag.
   This leaves 30,584 eligible files. The size threshold removes zero-size and
   short files: a 1,000-level ascent block alone is about 80 KB.
3. Group the eligible files by (station, year, month, hour) into 1,091
   groups. In each group, take 4 files at evenly spaced day-rank positions,
   or every file when the group has 4 or fewer.
4. Result: 4,287 files, 1,360,721,684 bytes, pinned in `sources.tsv` by key,
   size, MD5 and LastModified. Hours: 2,219 at 00Z and 2,068 at 12Z. About
   1,070 files per year. Per station: 384 for each twice-daily station; fewer
   for 61980, 78897 and 89642 (patchier coverage) and for 61998 and 91925
   (once daily).

`discover.sh` is author-time documentation and is not part of the download
path.

## Download

`download.sh` fetches exactly the 4,287 pinned keys with curl. It runs 8
transfers in parallel from a generated curl config, with retries and a
stall-based speed limit. It then validates each file's size, MD5 and CSV
header (`numer_sta,date,`). Bad or partial files are deleted and refetched,
for up to 5 passes. Total: about 1.36 GB.

## Build (`rs_hr.py build`)

A file holds one or more blocks. Each block is a `numer_sta,...` header line
and its value line, then the `p_niv,altitude,t,td,dd,ff,dur_dep,dep_lat,dep_lon`
column line, then `nb_niv` level rows. An optional `p_cis,...` wind-shear
block may follow. Build processes each file as follows:

- **Pick the main ascent block.** Partial-message blocks have `ht_sta_mer` set
  to `mq` or `999999`, start mid-profile and lie on a 1 Pa lattice. They are
  not candidates. Among the blocks with a real station height, the one with
  the most rows is chosen. If any station-level block's `nb_niv` differs from
  its row count, the file is rejected.
- **Handle missing values.** Rows whose `p_niv` is empty or `mq` are dropped
  and counted per sample (`missing_dropped`). Any other non-integer value
  rejects the ascent.
- **Reject failing ascents.** An ascent is rejected if it has fewer than 1,000
  valid levels, starts below 85,000 Pa, has any value that is not a multiple
  of 10 Pa, or has a value outside 0 < p ≤ 110,000. Each rejected file is
  logged with its reason to `filtered/<id>/rejected_sources.jsonl`.
- **Write the sample.** `p_niv` is written in file order as little-endian
  int32 to `samples/<id>/rs_hr_ascent_pressure_pa_i32/<station>_<YYYYMMDDHH>.bin`.
  `index/<id>/samples.jsonl` records station, launch time, `rs_type`, min,
  max and SHA-256 for each sample.

Altitude, temperature, dew point, wind and drift are deliberately not emitted.
They are different quantities, and adding them would mix regimes or create
sibling series.

## Verify (`rs_hr.py verify`)

An independent byte-level parser re-derives each ascent and requires an exact
match with the emitted sample. Verify also checks:

- the source MD5s;
- that the set of rejected files matches the build;
- every index field;
- per sample: on the 10 Pa lattice, within range, at least 100 distinct
  values, and a span of at least 20,000 Pa;
- no duplicate samples;
- the repository floors;
- that the manifest `sample_count` and `total_size_bytes` match the output.

## Notes

- Values are mostly non-increasing. Small pressure increases near the surface
  or in turbulence are kept as published, and repeated values are common
  (about 20% zero steps). Surface values exceed 65,535 Pa, so the 17th bit is
  needed.
- The `rs_type` codes 163 and 177 are taken from the file headers. Their
  mapping to specific Meteomodem sonde models is not verified by this recipe.

## Realized output (build 2026-12-16)

- 4,287 sources downloaded and MD5-validated (1,360,721,684 bytes).
- 4,279 samples, 12,626,212 int32 values, 50,504,848 bytes. Levels per
  ascent: min 1,044, median 2,974, max 6,254. No missing `p_niv` rows were
  dropped. No ascent was rejected for leaving the 10 Pa lattice.
- 8 files rejected, logged in `filtered/<id>/rejected_sources.jsonl`:
  - 4 with only a partial-message block and no station-level block;
  - 1 Kerguelen file whose station block starts at 35,000 Pa;
  - 1 Cayenne file with 980 levels;
  - 2 Tahiti files with values above 110,000 Pa at negative altitude (bad
    pressure data).
- Samples per station: 07110 384, 07145 383, 07510 384, 07645 384, 07761 384,
  61980 295, 61998 191, 78897 299, 81405 383, 89642 234, 91592 384, 91925 192,
  91938 382.
- Samples per hour: 2,217 at 00Z and 2,062 at 12Z.
- rs_type counts: 163 = 2,243 and 177 = 2,036.
- Level-to-level steps, from every 10th sample: 19.1% zero, 80.9% decreasing,
  and fewer than 0.05% increasing. Most steps are 10-100 Pa.
