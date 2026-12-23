# MRO Mars Climate Sounder DDR retrieved temperature profiles (float64)

The Mars Climate Sounder (MCS) on Mars Reconnaissance Orbiter is a 9-channel
limb-scanning IR radiometer built by JPL. The Level-2 pipeline (v6.2.1, part
of the 2023-2025 reprocessing) retrieves vertical profiles of temperature,
dust, water ice and CO2 ice on a fixed 105-level pressure grid. The NASA PDS
Atmospheres Node publishes them as monthly volumes `MROM_2001` (2006-09)
through `MROM_2239` (2026-07). Each volume holds 4-hourly ASCII products
`YYYYMMDDHH_DDR.TAB`, and each product holds a few hundred to ~1,400 profiles.

This recipe collects **one quantity**: the retrieved temperature `T` (K) of
every valid level of every profile. It is printed as a fixed 3-decimal real
(0.001 K lattice, ~6 significant digits) and parsed to the correctly rounded
IEEE float64.

## Scope

- 233 products, one per monthly volume (every volume listed in the data root;
  the archive has no volumes for 2037-2039, 2213, 2235 or 2236).
- Per volume: products from `INDEX/INDEX.TAB` sorted by name, skipping
  partial products whose START..STOP span is shorter than 3.5 h (outage
  restarts, 0.7% of all products, some with a single profile). The first
  product whose label and header pass the checks is taken. In practice this
  is the first complete product of the month.
- Every selected header reads `Level 2 pipeline v6.2.1 processed with mode = 1
  in 2D`; download.sh rejects any other header. The family is therefore one
  retrieval regime.
- 123,079 profiles in total, 282-1,388 per product (median 410).
  2,210,429,963 download bytes (per-file SHA-256 pinned in `sources.tsv`).
- Realized output: 8,785,519 float64 values, 70,284,152 bytes, 233 samples
  (20,585-79,188 values per sample, median 32,184). 4,137,776 fill levels were
  dropped (~32% of levels). Realized T range is 90.000-272.534 K. The exact
  value 90.000 K occurs 50 times, which looks like a lower clamp in the
  retrieval; those values are kept as printed.
- Volume numbers skip 2037-2039 (archive gap for 2009-09..2009-11, consistent with the 2009 MRO safe-mode period), 2213, 2235 and
  2236. Most months start with the 00 UTC product of day 01. A few start later
  (e.g. MROM_2040 2009-12-15, MROM_2237 2026-05-15) because earlier products
  are missing or partial.

## Natural record

One `YYYYMMDDHH_DDR.TAB` product = one sample: the archive's Level-2 product
unit, listed one row per product in `INDEX.TAB`. A single profile has only
~70 valid levels, too small to be a sample. Profiles are never split, and
products are never concatenated.

## Conversion

- `build.sh` (line parser): skips the `#` header and finds the two `1,`
  column-name lines. The second (DDR2) gives the level-row field names, and `T`
  is located by name. DDR1 profile rows contain quoted strings. Level rows
  have exactly 15 fields, and every profile must have exactly 105 of them. A
  `-9999` fill T is dropped. Any other token must match `\d{2,3}\.\d{3}`, give
  `round(v*1000)` equal to the printed milli-K digits, and lie in [80, 360] K.
  Values are packed `<d` in stored order: profile-major, then levels from high
  pressure (lower atmosphere) to low pressure.
- `verify.sh` (independent decode): uses the PDS label layout, i.e.
  `^TABLE` offset, 17,954-byte records, DDR2 container at byte 1050 with
  105 x 161 bytes, and T at `MCS_DDR2.FMT` START_BYTE 17 / 8 bytes. It
  byte-compares every sample, checks index fields, min/max (computed from the
  stored float64), distinctness, duplicates, floors and manifest totals.

Pressure, T_err, Dust/H2O/CO2 opacities, Alt/Lat/Lon and the DDR1 profile
geometry are not emitted. Dust is a separate quantity, and in probes its
5-significant-digit scientific notation was noise-like.

## License

NASA science data from a NASA-led mission. https://science.data.nasa.gov/about/license:
"Unless the data file is marked with a restrictive notice or license, data that
is provided from a NASA-led mission including observations, engineering,
calibration, and auxiliary data are licensed as Creative Commons Zero. There
are no restrictions on the usage of these data." The DDR labels carry no
restrictive notice.

## Running

```bash
bash staging/nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64/download.sh   # JOBS=4 parallel, resumable
bash staging/nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64/build.sh
bash staging/nasa_pds_mro_mcs_ddr_retrieved_temperature_profile_f64/verify.sh
```

`discover.sh` is optional and metadata only (INDEX.TAB, LBL, header range
GETs). It documents how `sources.tsv` was produced and writes
`sources.discovered.tsv` for comparison. atmos.nmsu.edu often answers with
empty replies (curl 52) and runs at roughly 0.3 MB/s per connection. The
download therefore retries, resumes `.part` files and is stall-bounded rather
than time-bounded.
