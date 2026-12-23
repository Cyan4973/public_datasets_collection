# BatICM BAIC EU500 charging records: BMS maximum cell temperature (int8)

Pack maximum cell temperature, in integer degC, logged by the battery
management system during every charging session of 20 BAIC EU500
battery-electric vehicles. Each vehicle has a CATL NCM pack: 145 Ah nominal,
90 cells in series, 32 temperature sensors. The records cover about 29 months
(2019-07 to 2021-11) at an 8-10 s cadence. The recipe writes one int8 sample
per vehicle pack, in stored row order.

- Source: <https://github.com/BatICM/battery-charging-data-of-on-road-electric-vehicles>,
  pinned at commit `36fef4bd99f626561e2d138a40ccff3d1f3ddfc2`.
- License: MIT (repository `LICENSE`, "Copyright (c) 2023 Michael Teng"). The
  data archives sit in the same repository as that LICENSE.
- Citation (the README requires it): Deng Z, Xu L, Liu H, Hu X, Duan Z, Xu Y.
  *Prognostics of battery capacity based on charging data and data-driven
  methods for on-road vehicles.* Applied Energy 339 (2023) 120954,
  doi:10.1016/j.apenergy.2023.120954.

## Material

| | |
|---|---|
| Series | `max_cell_temperature_i8` (primary) |
| Source field | `max_temperature (℃)` column of `#k.csv` |
| Natural record | one vehicle pack's complete released charging log (`#k.rar` → `#k.csv`) |
| Samples | 20 (packs #1..#20) |
| Values | 16,100,666 (704,956-856,190 per pack) |
| Type | int8, 1 byte per value |

## Pipeline

- `download.sh` fetches the 20 archives (230,024,681 bytes) plus `LICENSE`,
  `README.md` and `capacity_extract.py` from raw.githubusercontent.com. The
  `#` in file names stays percent-encoded as `%23` in the URLs. It checks each
  file's size and git blob SHA-1 against `scripts/members.tsv`, plus SHA-256
  where one is pinned. It then checks the RAR5 header CRCs and that each
  archive holds a single member with the pinned name, unpacked size and CRC32
  (`scripts/rar5.py`, pure stdlib), and checks the `bsdtar -tf` listing. It
  also fails if the MIT grant or the citation text changes. It requires
  system `bsdtar` (libarchive with RAR5 support).
- `build.sh` (`scripts/build.py`) handles one pack at a time:
  1. Extract it with `bsdtar -xf <rar> -C <fresh empty dir>`. Never use
     `-xOf`: in the probed libarchive 3.5.3 build, the stdout path returned
     wrong bytes.
  2. Check the CSV size and CRC32 against the pins.
  3. Read it with `csv`, requiring the exact 11-column header.
  4. Find `max_temperature (℃)` by name.
  5. Write int8 values in file order.

  The extracted CSV is deleted after each pack. Statistics go to
  `filtered/<id>/build_stats.json`.
- `verify.sh` (`scripts/verify.py`) re-extracts every archive into its own
  directory and checks it against the RAR5 header CRC, using its own parse.
  It re-parses the CSV by plain line splitting and regex rather than the
  `csv` module, then applies the same drop rules. It requires byte-identical
  samples, a consistent index and manifest totals, the floors, and
  non-constant series with at least 100 value changes.

## Missing values and placeholders

- An empty or `NaN` max_temperature cell drops the row, and the row is
  counted. None occur in any of the 20 packs.
- A row with `max_temperature == 0` and `min_temperature == 0` is a BMS
  dropout placeholder: both extremes are zeroed while the neighbouring rows
  read 30-40 °C. Such rows are dropped and counted: 62 over the 20 packs,
  0-12 per pack. More than 0.1 % in any pack is fatal.
- Any other non-integer token, or any value outside -128..127, is fatal.
- Nothing is filled, clamped or interpolated. Runs of identical values are
  genuine held 1 °C readings and are kept.

## Width

The width is int8 because Celsius is signed and the source column is a plain
signed decimal. Over all 20 packs the non-placeholder range is 9..49 °C,
with no negative readings: the pack is warm while charging, even in winter.
So the sign bit is never used in the realized output, and uint8 would hold
the same bytes. The build logs the observed range and the negative-value
count.

## Scope choices

- `min_temperature` is not emitted. Almost everywhere it runs 1-3 °C below the
  maximum, so it would be a sibling clone of the same regime.
- SOC, voltages, currents and energy are not 8-bit quantities, so they are not
  emitted either.
- No session cutting, sorting, resampling or sharding is done. Each sample is
  a vehicle's complete record.

## Breadth probe (authoring)

Strict v2 was run from /tmp, first on packs #1 and #15, then on the full
20-pack scratch build (16.1 M int8 values). Both verdicts were **OK**, with
no redundant series, no sibling clones and no fill warning (mode share 0.095).

On the full build, the nearest family was
`pgc_arcticdem_v41_mosaic_dem_count_u8` at fdist 0.140. It is not a clone:
d_bf 0.69 and c_top3 1.12. The nearest temperature families were
`dew_point_temperature_degf_i8` (TR OOD and ASOS), at fdist 0.23 with d_bf
of about 2.

The material compresses very well (best bruteforce ratio about 65x, top
operation `zl.delta_int`, production gap +1.8 %), because the 1 °C readings
change only about every 60-70 rows.
