# MeteoSwiss OGD hourly airborne pollen concentration (uint16)

Hourly mean airborne pollen concentration, in pollen grains per cubic metre of air
(integer, unit `No/m³`), from the MeteoSwiss national **automatic** pollen
monitoring network. The network has run the automatic method since 2023-01-01.
The data come from MeteoSwiss Open Government Data (STAC collection
`ch.meteoschweiz.ogd-pollen` on data.geo.admin.ch).

- **Scope:** all 15 stations listed in `ogd-pollen_meta_stations.csv` (PBE, PBS,
  PBU, PCF, PDS, PGE, PLO, PLS, PLU, PLZ, PMU, PNE, PPY, PSN, PZH), crossed with
  the 7 hourly taxa: `kaalnuh0` alder, `kabetuh0` birch, `kacoryh0` hazel,
  `kafaguh0` beech, `kafraxh0` ash, `kaquerh0` oak and `khpoach0` grasses.
  That gives 105 samples. The period is 2023-01-01 00:00 to 2025-12-31 23:00
  UTC, which is the whole automatic era in the `h_historical_2020-2029` files.
- **Sample:** one station × taxon column, about 25,000–26,000 hourly values
  (about 51 KB), in native time order. Stations are never concatenated.
- **Series:** one primary series, `pollen_hourly_grains_per_m3_u16`. All taxa
  share one quantity, unit (integer `No/m³`), instrument network and cadence.
  The published values are integers, but the effective single-particle step
  depends on the taxon (see "Value lattice" below). Each sample is a single homogeneous scalar column. The taxon and
  station are recorded in the index (`parameter_shortname`, `taxon`,
  `station_abbr`). Taxa differ in their seasonal window and peak magnitude in
  the same way stations do. They are not separate regimes, so they are not split
  into sibling series.

## What is excluded and why

- **Manual Hirst data** (`*d0`, `*d1` daily and `*y0` annual parameters, and the
  `d_historical`/`y` files): this is a different method and cadence, so it is
  never downloaded or mixed in.
- **`h_recent` and `h_now`:** these are rolling files that overlap the
  historical file and change every day.
- **PJU (Jungfraujoch):** it has an hourly file, but it is not in
  `meta_stations` or `meta_datainventory`, and its data start only on
  2024-07-15.
- **BLR, PME, PVI:** they have no hourly file.

## Conversion

`scripts/pollen.py` does the conversion, and its docstring holds the exact rules:

1. The CSV is decoded as latin-1, split on `;`, and columns are **mapped by
   header name**. The file column order is betu, poac, alnu, cory, fagu, frax,
   quer.
2. Every row must have 9 fields and carry the file's own station code. Its
   timestamp must be in `dd.mm.yyyy HH:MM` format and strictly increasing.
   Otherwise the file is rejected.
3. Rows outside 2023-01-01 00:00 to 2025-12-31 23:00 are dropped and counted.
   If MeteoSwiss republishes the file with 2026 rows appended, the output does
   not change.
4. **An empty cell is missing.** It is dropped and counted per sample
   (`missing_dropped`) and never imputed. Hours with no row at all are not
   inserted (`hours_without_row`). A negative integer cell is a physically
   impossible sentinel: it is dropped and counted (`negative_dropped`), and a
   file with more than 10 of them is rejected. In the 2026-02-19 files there is
   exactly one, at PLU 2024-05-16 05:00 for oak (`-1`), in a row where every
   other taxon is empty. Any other non-digit value, or one above 65535, rejects
   the file.
5. Each value is written unchanged as little-endian uint16. A published `0`
   is a value and is kept (see the next section). The index records
   `nonzero_count`, `zero_fraction`, `missing_dropped`, `hours_without_row` and
   `negative_dropped` per sample.

## Zeros are season-gated published values

The series are strongly zero-inflated: 0.853 of all values are zero
(2,269,555 of 2,660,149). Per sample the zero fraction runs from 0.61
(grasses) to 0.97 (hazel at Davos). The full per-sample table is at the end of
this README.

**Most of these zeros come from MeteoSwiss's season gating, not from the
instrument.** Outside each taxon's season, MeteoSwiss publishes `0` for every
station: the gating is network-wide. A repair-phase re-derivation from the
2026-02-19 files over the 2023–2025 window shows:

- **Values on dead days:** 2,003,622 values, 0.753 of the total, fall on
  calendar days when that taxon has no non-zero value at any of the 15
  stations. On the remaining network-active days (656,527 values), the zero
  fraction is 0.405.
- **Season boundaries are shared across stations.** The last non-zero day is
  the same at every station for:
  - birch in 2025 (12.05.2025);
  - beech in 2024 (28.05.2024; first day 11.04 or 13.04);
  - oak in 2024 and 2025 (28.05).

  In other taxon-years the station first and last days fall in a narrow
  shared band, plus a few isolated stragglers.
- **Birch** has no non-zero hour in January–February or June–December in
  any station-year. By month, its non-zero fraction is 0.215 in March,
  0.795 in April and 0.242 in May.
- **November:** all 29,156 November station-hours are zero for all 7 taxa.

So these zeros are published values: `0 No/m³` is not a missing sentinel,
because missing data is an empty cell and is dropped. They are kept unchanged
as the native operational product. Most of them are season-gated values,
though, not instrument-measured absence. The sparsest sample, Davos hazel,
still has 872 non-zero hours, and every sample has at least 50 (checked by
verify).

**Gate status:** `gate.py` passes. The Strict v2 similarity check raised a
**fill warning** for this family: value 0 has a mode share of 0.856 of the
sampled elements, above the 0.80 threshold. The justification is the
season-gating description above. The zeros are not inserted no-data,
trimming them would change the published product, and the judge asked that
they be kept.

## Value lattice

The values are published as integers, but they are not unit particle counts.
The smallest non-zero values, pooled over stations, imply a taxon-specific
single-particle step:

| taxa | step | evidence |
|---|---|---|
| alder, ash, oak | about 2.2 | values 2, 4, 7 dominate; 3 and 5 are rare |
| grasses | about 3 | 3, 6 |
| beech | about 3.6 | 4, 7 |
| birch | about 7.6–8 | 8, 15 |
| hazel, 2023–2024 | about 8 | 8 |
| hazel, 2025 | about 3 | 3, 6, 8 |

This fits particle counts multiplied by taxon-specific conversion factors
before rounding. The values are stored unchanged; nothing is rescaled.

In season, the values form bursty episodes modulated by the time of day. The
per-sample maximum ranges from 161 (oak at Davos) to 12,687 (birch at Payerne),
and per-sample distinct values range from 56 to 510. Median of the per-station
maxima by taxon: birch 4,345, ash 2,442, alder 1,697, oak 1,340, grasses 1,275,
hazel 915, beech 505.

## Integrity

- `download.sh` fetches the terms page (it requires `CC BY 4.0`), the STAC
  collection (it requires license `CC-BY`), the STAC item listing and the three
  metadata CSVs.
- It checks that all 15 stations and all 7 h0 parameters (granularity H,
  Integer type, 0 decimals, unit No/m³) are present, and that the data
  inventory starts each one on 01.01.2023.
- It downloads each station file whole: the server ignores Range, and each file
  is under 1 MB.
- It verifies the sha256 of every file against the live STAC `file:checksum`
  multihash (`1220` followed by the sha256). It compares that checksum with the
  2026-02-19 pin in `scripts/pinned_files.tsv`. `STRICT_PIN=1` refuses drift.
- It validates each header by name, the station column and the first timestamp.
- `verify.sh` (`scripts/verify_pollen.py`) re-derives every sample with an
  independent parser and compares bytes, sha256 and manifest totals. It also
  checks the index fields, including `nonzero_count`, `missing_dropped` (empty
  cells in the window), `hours_without_row` (26,304 minus rows in the window)
  and `negative_dropped`, so the full missing-value policy is re-checked. It rejects samples with fewer than 1,000 values, a single distinct
  value, or fewer than 50 non-zero values.

## License

MeteoSwiss terms of use (https://opendatadocs.meteoswiss.ch/general/terms-of-use)
say: "The 'Open Data' of MeteoSwiss are published accordingly under the Creative
Commons Licence CC BY 4.0." They also require the attribution **"Source:
MeteoSwiss"**.

## Download size

On 2026-12-24 the download was 15 CSVs totalling 14,016,669 bytes, plus about
0.1 MB of metadata, STAC JSON and the terms page (14,143,180 bytes in all).

## Realized output

- 105 samples, 2,660,149 uint16 values, 5,320,298 bytes.
- Values per sample range from 23,424 to 26,190 (median 25,764). The window
  holds 26,304 hours; the shortfall is hours without a row (114–2,814 per
  station) plus empty cells (15–1,306 per station, summed over taxa).

## Per-sample zero fractions

Fraction of exact zeros per sample (the build writes this table to
`filtered/<id>/zero_fraction_table.tsv`). Columns: alder, birch, hazel, beech, ash,
oak, grasses.

| station | kaalnuh0 | kabetuh0 | kacoryh0 | kafaguh0 | kafraxh0 | kaquerh0 | khpoach0 |
|---|---|---|---|---|---|---|---|
| PBE | 0.856 | 0.892 | 0.928 | 0.922 | 0.874 | 0.878 | 0.636 |
| PBS | 0.863 | 0.894 | 0.919 | 0.921 | 0.866 | 0.876 | 0.646 |
| PBU | 0.833 | 0.898 | 0.888 | 0.927 | 0.861 | 0.881 | 0.663 |
| PCF | 0.918 | 0.898 | 0.953 | 0.939 | 0.885 | 0.895 | 0.657 |
| PDS | 0.899 | 0.907 | 0.965 | 0.955 | 0.925 | 0.911 | 0.703 |
| PGE | 0.853 | 0.900 | 0.907 | 0.927 | 0.855 | 0.871 | 0.641 |
| PLO | 0.798 | 0.883 | 0.875 | 0.932 | 0.868 | 0.871 | 0.676 |
| PLS | 0.861 | 0.888 | 0.895 | 0.916 | 0.857 | 0.861 | 0.618 |
| PLU | 0.784 | 0.882 | 0.875 | 0.935 | 0.853 | 0.868 | 0.643 |
| PLZ | 0.842 | 0.901 | 0.909 | 0.929 | 0.870 | 0.889 | 0.651 |
| PMU | 0.866 | 0.891 | 0.920 | 0.923 | 0.872 | 0.880 | 0.649 |
| PNE | 0.882 | 0.894 | 0.930 | 0.922 | 0.867 | 0.872 | 0.643 |
| PPY | 0.862 | 0.897 | 0.907 | 0.938 | 0.862 | 0.871 | 0.611 |
| PSN | 0.760 | 0.875 | 0.853 | 0.922 | 0.832 | 0.847 | 0.610 |
| PZH | 0.865 | 0.899 | 0.903 | 0.915 | 0.864 | 0.879 | 0.656 |
