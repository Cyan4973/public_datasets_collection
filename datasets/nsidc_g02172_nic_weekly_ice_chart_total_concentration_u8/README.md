# NIC Arctic weekly ice charts, total concentration codes (NSIDC G02172 v1, u8)

Data set: **U.S. National Ice Center Arctic Sea Ice Charts and Climatologies in
Gridded Format, 1972-2007, Version 1 (NSIDC G02172)**,
<https://nsidc.org/data/g02172/versions/1>, DOI
[10.7265/N5X34VDB](https://doi.org/10.7265/N5X34VDB).

U.S. National Ice Center analysts drew these operational Arctic ice charts from
AVHRR, SSM/I, SAR and aircraft and ship reconnaissance, and coded them as WMO
egg-code / SIGRID polygons. NSIDC rasterized each chart onto the 25 km Na25
EASE-Grid (361 x 361 cells, North Pole at the centre cell). This recipe takes
the **total concentration** layer of every chart: 1,706 files
`nic_weekly_YYYY_MM_DD_tot.v0.bin`, weekly from 1972-01-03 to June 2001 and
biweekly from June 2001 to 2007-12-31.

## Output

- One series, `nic_total_ice_concentration_code_u8`, role `primary`,
  `native_numeric`.
- One sample per chart: the 130,321 source bytes, unchanged, as a row-major
  361x361 uint8 grid (`samples/<id>/nic_total_ice_concentration_code_u8/nic_weekly_YYYY_MM_DD_tot_361x361.bin`).
- 1,705 samples, 222,197,305 bytes. The 1,706 downloaded charts include one
  upstream reissue: `nic_weekly_2007_07_16_tot.v0.bin` is byte-identical to
  `nic_weekly_2007_07_02_tot.v0.bin`. The build keeps only the first
  occurrence of a byte-identical chart and lists the skip in
  `ingest_stats.json`; verify checks that the output has no duplicates.
- Index: `index/<id>/samples.jsonl`, one row per chart with its date, sha256,
  min/max and code histogram. Aggregate statistics, including the distinct land
  masks and duplicate charts, are written to `filtered/<id>/ingest_stats.json`.

## Code table

Source: G02172 user guide v1.0, Table 1. Section 1.1.1.1 says it applies to the
weekly `.bin` files.

| value | meaning |
|---|---|
| 0 | ice free |
| 5 | less than 1/10 (open water), or bergy water |
| 10 ... 90 | 1/10 ... 9/10 |
| 95 | more than 9/10, less than 10/10 (SIGRID 91) |
| 100 | 10/10 (SIGRID 92) |
| 15, 25, ..., 85 | average of a charted range, e.g. 7/10-10/10 -> 85 (user guide section 3.1.1) |
| 108 | fast ice |
| 157 | undigitized (SIGRID code; the guide cites 1978-01-22. In the full build it occurs in 945 charts, 1972-1994 only, 0.02% of cells) |
| 253 | areas not covered (includes the grid corners south of 45 N) |
| 254 | land |
| 255 | land, according to the ancillary spreadsheet only (allowed, never occurs in the full build) |

The ancillary spreadsheet `sea-ice-charts-WMO-interpretation.xlsx` (revised
2006-08-17) disagrees with the user guide. It labels 253 = unknown,
254 = no data, 255 = land, and it does not list 157. In all 1,705 built charts,
254 covers exactly 61,737 cells (about 47%), and only two distinct 254 masks
occur (see below). That matches the user guide's "land". 253 covers 18,643
cells per chart (17,921 from 2005), and in the probes 16,736 of them lie south
of 45 N per `Na25_LAT_LSB.bin`. So the
recipe follows the user guide's labels. Either way the codes are kept
**exactly as stored**: no remap of 95/108/15-85, no masking of 253/254/157.

The allowed set in download, build and verify is therefore
{0, 5, 10, ..., 100} ∪ {108, 157, 253, 254, 255}. Any other value is fatal.
Codes seen in the full build: 0, 5, 10, 15, 20, 25, 30, 40, 50, 55, 60, 70,
75, 80, 85, 90, 95, 100, 108, 157, 253, 254 (255 and 35/45/65 never occur).
Cell shares: 254 47.4%, 0 23.7%, 253 14.3%, 95 7.9%, 100 3.0%, 108 1.3%,
90 0.7%, the remaining concentration codes 0.2-0.4% each, 157 0.02%;
15/25/55/75/85 are very rare (14-124 cells in total).

## Homogeneity notes

All samples share one product, one agency, one grid, one code table and one
variable (total concentration). Known regime variation within the family:

- **1972-1978**: fewer concentration levels per chart. The 1972-01-03 chart
  has only 0/30/95/108 plus the special codes, while later charts have 14-17
  distinct codes. Fast-ice information is unreliable before 1976 (user guide).
  The coding and grid are the same.
- **Pre-1995 vs 1995-2007**: the source changes from EWG Atlas 25 km SIGRID
  rasters to NIC E00 vectors rasterized by NSIDC. The guide documents
  discontinuities, including a different embedded land mask. The build counts
  the distinct land masks in `ingest_stats.json`. In the full build there are
  exactly 2 land masks: every chart from 1972-01-03 to 2004-12-20 (1,628)
  shares the first, and every chart from 2005-01-03 to 2007-12-31 (77) shares
  the second.

Excluded on purpose: the `*_fst`, `*_myr` and `*_thn` partial-concentration
siblings (506 each, 1995-2007; a different code population), the climatology
products (`binary/`, `G02172_binary.tar`: min/max/median/quartile/occurrence
composites, a different material), the GIF browse images, and the successor
data set G10033 (2003-present, different grid and format).

## Run

```bash
bash staging/nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8/download.sh   # ~222.8 MB
bash staging/nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8/build.sh
bash staging/nsidc_g02172_nic_weekly_ice_chart_total_concentration_u8/verify.sh
```

`download.sh` works as follows:

1. Fetches the `weekly/` Apache listing and keeps the `*_tot.v0.bin` rows.
2. Requires exactly 1,706 of them (1972_01_03 to 2007_12_31), each listed at
   130,321 bytes, with the pinned inventory sha256.
3. Fetches the files with curl (4 parallel transfers, retries; up to 4 rounds
   for missing files).
4. Validates each file before renaming `.part` to the final name: exact size,
   only documented codes, land present, at least two ice codes.
5. Writes `charts_sha256.tsv`.

It never constructs dates, because a missing date returns a 153-byte HTML 404
page. A re-run revalidates cached files and fetches only the missing ones.
`G02172_BASE_URL` can point at an exact mirror of `/NOAA/G02172`.

## License and citation

The data are a U.S. Government work (U.S. National Ice Center), distributed by
NOAA@NSIDC, and in the public domain (17 U.S.C. 105; NOAA open data
dissemination policy). NSIDC's condition of use: *"As a condition of using
these data, you must cite the use of this data set."* Cite:

> U.S. National Ice Center. Compiled by F. Fetterer and C. Fowler. 2006,
> updated 2009. U.S. National Ice Center Arctic Sea Ice Charts and
> Climatologies in Gridded Format, 1972-2007, Version 1 (G02172), weekly total
> concentration charts. Boulder, Colorado USA. NSIDC: National Snow and Ice
> Data Center. https://doi.org/10.7265/N5X34VDB.
