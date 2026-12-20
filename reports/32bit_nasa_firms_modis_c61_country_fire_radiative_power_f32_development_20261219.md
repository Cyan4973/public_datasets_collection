# NASA FIRMS MODIS per-detection fire radiative power float32 development

## Outcome

Accepted `nasa_firms_modis_c61_country_fire_radiative_power_f32`. It is the first
per-detection active-fire radiative power family in the corpus. The two nearest
families hold different material:

- `modis_active_fire_mask_u8` stores MOD14A2 8-day gridded fire-mask class codes.
- `esacci_fire_modis_grid_burned_area_f32` stores monthly gridded burned area.

This recipe stores the pixel-integrated FRP (MW) of every MODIS active-fire
detection. It is a heavy-tailed point-event sequence in acquisition order.

Naming caveat: the id says "c61" because the scout card did. The 2001-2017 rows
carry the FIRMS version string `6.2`, and FIRMS does not document which MCD14ML
collection that string maps to. The FIRMS FAQ says C6.1 changed only L1B
calibration, not the fire algorithm. The manifest name and description make no
C6.1 claim, and the README documents the uncertainty.

## Source and rights

- Source: NASA LANCE FIRMS Country Yearly Summary (Standard Processing),
  `https://firms.modaps.eosdis.nasa.gov/data/country/zips/modis_<yyyy>_all_countries.zip`
  for 2001-2017.
- Download: 17 zips, 1,345,324,020 bytes in total. Each zip is pinned by exact
  size, MD5 (equal to the server ETag), central-directory entry count, CSV
  member count and uncompressed CSV total in `scripts/resources.tsv`. Local
  SHA-256 digests are written to `SHA256SUMS.local`.
- License: CC0-1.0. The NASA Earthdata Data Use Guidance (fetched live) says:
  "Unless the content is marked with a use restriction or license, data
  provided from a NASA-led mission are licensed as Creative Commons Zero
  (CC0)."
- Other FIRMS evidence:
  - The FIRMS FAQ answers "Are there any restrictions on using data or imagery
    from FIRMS?" with "NASA promotes full and open sharing of data" and a
    citation request.
  - The shipped AttributesReadme.txt marks no restriction.
  - The FIRMS acknowledgment is in the manifest `citation`.

## Shape and conversion

- Natural record: one country-year CSV member,
  `modis/<yyyy>/modis_<yyyy>_<Country>.csv`.
- Sample: the complete `frp` column of that member, in file order. Rows are
  strictly ordered by acq_date/acq_time.
- Selection:
  - Members with fewer than 5,000 rows are excluded (2,327 members, logged).
  - Members whose version is not `6.2` are excluded whole: 34 Morocco/Somalia
    member-years at `6.03`, all below the floor anyway.
  - Every row of every member is validated: 15 fields, one version per member,
    MODIS, Terra/Aqua, in-year date, type 0-3, frp on the lattice.
- Conversion: decimal text goes through `float()` to binary32 via `array('f')`,
  written as raw little-endian. There is no scaling, sorting or remapping.
- Width: float32 is the honest width. x10 integers would need 17 bits, and
  binary16 round-trips only about 20% of values.
- Negative values: the source has 4 negative FRP retrievals (a
  background-subtraction artifact). They are kept verbatim, counted in the
  index `negative_count`, and capped at 100 by verify.
- Kept rows: hotspot types 0-3 and both satellites. Only the frp column is
  emitted.

## Accepted output

- Years: 2001-2017. Samples per year: 50-70. Countries: 81
- Source rows validated: 76,580,370. Rows emitted: 74,696,618 (97.5%)
- Primary samples: 1,109
- Primary values: 74,696,618
- Primary bytes: 298,786,472
- Sample size: minimum 5,021 values, median 33,258, maximum 700,531 (Brazil 2007)
- Value range: -59.2 to 13,294.5 MW. Zero fraction 0.032%
- Type mix: type 0 72,768,712; type 2 1,896,019; type 3 16,136; type 1 15,751
- Satellite mix: Aqua 47,790,461; Terra 26,906,157
- Aggregate SHA-256 of the samples concatenated in index order:
  `0ed58b7ff4f4d72fbf4dab454a6df4f01e75ddf3fd4c9062050c57c770fd1cfe`
- Strict v2: OK. best_bf 3.163 (top op `zl.tokenize_numeric_sorted`),
  gap_pct 0.76. Nearest family is `google_clusterdata2011_task_usage_f32` CPI
  (fdist 0.218, d_bf 22%, c_top3 32%), which is not a clone. No fill, sibling
  or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I re-ran it myself, exit 0. It re-derived all 1,109 samples
  byte-exact with an independent integer-tenths parser, checked the exact
  qualifying-member set, and confirmed that index min/max equal the stored
  float32 values.
- Bytes: I decoded 8 samples with `struct`.
  - Medians are 14-37 MW, p99 217-1,164 MW, and every value is on the lattice.
  - Distinct values per sample: 1.6k-9.7k. Adjacent repeats: 0.2-0.6%.
  - Byte-plane check: byte 2 is fully used, and the low byte shows the expected
    decimal-tenths mantissa pattern.
  - I confirmed the Australia 2013 `-0.9` row and the date/time monotonicity
    directly in the source CSV.
- Rights: I fetched the Earthdata CC0 page, the FIRMS FAQ and
  AttributesReadme.txt live and quoted them above. No script contains
  credentials.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` found no FRP
    family locally, in the registry, or downstream.
  - `--url` crashed on an unrelated recipe URL (a tool bug), so I grepped
    `datasets/` and `staging/` manually: no other `firms.modaps` reference.
  - The downstream le-u32 tree has only firecci51 burned area.
- Homogeneity: one unit, one lattice and one processing version. VIIRS and the
  `6.03`/`61.03` year blocks are excluded.
