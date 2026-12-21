# noaa_ncei_goes16_seiss_sgps_l1b_solar_array_current_dn_u16

GOES-16 spacecraft **solar-array current telemetry**, solar-array channels 1-4,
as native uint16 telemetry codes (DN). It is taken from the NOAA NCEI GOES-R
SEISS SGPS Level-1b daily files, which carry this power-subsystem telemetry
point next to the proton fluxes.

## What is collected

| series | source field | unit | sample |
|---|---|---|---|
| `goes16_solar_array_current_grp1_dn_u16` | `solar_array_current[:,0]` (group 1-4, mnemonic `EPS_SA_CHAN_1_4_RETRN_I`) | count (DN) | one UTC day, 86,400 uint16 |

- **Quantity.** The measured return current of solar-array channels 1-4 on the
  GOES-16 spacecraft, in raw telemetry counts. It has its own unit, valid
  range and long name: `solar array current in DN for 4 channel groups (1-4,
  5-8, 9-12, 13-16)`. It is not a flag, a count of entities or a proxy.
- **Representation.**
  - The codes are a 12-bit ADC value shifted left by 4, so every valid value
    is a multiple of 16. They are sample-and-hold, refreshed about every 4 s
    inside the 1-s product.
  - In sunlight the levels are about 26,000-31,300 DN, depending on season and
    array ageing.
  - During the two eclipse seasons around the equinoxes, the current drops to
    about 1,500 DN once a day near local midnight (about 04-05 UTC at
    GOES-East).
  - Codes are kept exactly as stored. No right-shift removes the 16-DN
    lattice, and no conversion to amperes is applied.
- **Scope.**
  - Every 7th UTC day from 2020-01-01 to 2025-04-02: 275 days, all present
    upstream.
  - This covers the GOES-16 span of the archive. It starts with the first
    archived day (2020-01-01). GOES-16 left GOES-East on 2025-04-07, which is
    the last day in the archive.
  - The rule was fixed before looking at the data. It samples every season,
    both eclipse seasons of every year, and five years of array degradation.
- **Realized output (build 2026-12-21).** 274 samples × 172,800 B =
  47,347,200 B. One day, 2020-07-22, was dropped by the day policy (68.4%
  fill). Kept days hold 108,593 fill values in total (0.46%); the worst kept
  day is 33.4% fill. Every kept day has at least 35 distinct valid values,
  no value is off the 16-DN lattice, and valid codes span 1488..31632 DN.
- **Download.** 1,062,137,594 B. Each file's size is pinned in `files.tsv`.
- **Excluded:**
  - columns 1-3 (groups 5-8, 9-12 and 13-16), which are statistically
    identical sibling channels, so one representative series is emitted;
  - every particle-flux, temperature, attitude and time variable;
  - MPS-LO, MPS-HI, EHIS and EXIS files, which carry the same telemetry;
  - GOES-17, 18 and 19, whose arrays and levels differ.

### Why weekly, not every day

`solar_array_current` is about 82 KB compressed inside a file of about
3.9 MB. All 1,920 archived days would mean about 7.4 GB of downloads for
about 330 MB kept. Sampling one day in seven keeps the download near 1 GB and
still covers every seasonal and eclipse regime. Making the sampling denser
only needs a change to `STEP_DAYS` in `scripts/sgps_sac.py` and a re-run of
`discover.sh`.

## Source and license

- Archive:
  `https://data.ngdc.noaa.gov/platforms/solar-space-observing-satellites/goes/goes16/l1b/seis-l1b-sgps/YYYY/MM/ops_seis-l1b-sgps_g16_dYYYYMMDD_v0-0-0.nc`
- These are U.S. Government works (NOAA/NESDIS; 17 U.S.C. 105).
- In-file globals:
  - `institution = "DOC/NOAA/NESDIS> U.S. Department of Commerce, ..."`
  - `license = "Unclassified data."`
  - Download, build and verify check both.
- NCEI ISO record `gov.noaa.ncei.swx:seis-l1b-sgps-goesr`:
  - It contains a citation request ("Cite this dataset when used as a
    source: ..."), the standard NCEI liability disclaimer, and a
    provisional-maturity no-warranty `useLimitation`. There is no use
    restriction.
  - Caveat: NCEI filled that SGPS-identified record with MPS-HI title and
    abstract text. No SGPS record with different terms was found.
  - The terms match those of the accepted `noaa_goes16_xrs_1s_flux_f32`
    recipe from the same server.
- Cite: *GOES-R SEISS SGPS L1b Data in Daily Aggregations*, NOAA National
  Centers for Environmental Information.

## Decode

The files are NetCDF4/HDF5. The 2020 files use superblock v0 (netCDF 4.6.3,
HDF5 1.10.4, 56 variables). Later files use superblock v2 (netCDF 4.8.0,
HDF5 1.10.6, 74 variables with alpha fluxes). In both, the layout of
`solar_array_current` is identical: shape (86400,4), chunks (2048,4,2), 43
chunks, shuffle(2)+deflate. Decoding uses `scripts/h5lite.py`, copied
unchanged from `datasets/noaa_cdr_seaice_conc_nh_daily_u8`. It is pure
stdlib.

Build (`scripts/sgps_sac.py`):

1. Resolve `solar_array_current` by link name. Require:
   - the exact LE uint16 datatype message;
   - shape (86400,4);
   - filters exactly `[shuffle(2), deflate]`;
   - chunk dims (2048,4,2);
   - 43 chunks tiling the rows, with filter mask 0;
   - attributes `units=count`, the exact long_name, `_FillValue=65535` and
     `valid_range=[0,65534]`.
2. Inflate each chunk to exactly 16,384 B and un-shuffle it. Concatenate,
   truncate to 86,400 rows, and take column 0.
3. Run the per-file checks:
   - globals: `dataset_name` equals the filename, `platform_ID=G16`,
     `orbital_slot=GOES-East`, license, institution, title, and
     `time_coverage_start` equals the filename date;
   - `product_time` start times are strictly increasing and inside the UTC
     day;
   - the group-1 label is `EPS_SA_CHAN_1_4_RETRN_I`, or the 2024+ spelling
     `EPS_SA_CHAN_01_04_RETRN_I`.

Verify (`scripts/verify_sgps_sac.py`):

- resolves links through the creation-order index;
- gathers column 0 straight from the two shuffled byte lanes, without a full
  un-shuffle;
- recounts fill, lattice and range;
- re-applies the day policy, byte-compares every sample, and checks the
  index, `ingest_stats.json` and manifest counts.

Self-test (`scripts/selftest_sgps_sac.py`):

- builds synthetic superblock-v2 files with the same structures, including a
  decoy variable that has an identical layout;
- checks that both decoders return the exact column;
- checks rejection of: wrong date, filename, license or platform;
  big-endian, signed, or shuffle-4 variants; a truncated or missing chunk; a
  missing variable; a wrong `_FillValue` or label; a bad `product_time`; and
  corrupted checksummed blocks;
- runs before download checks, build and verify.
- The superblock-v0 path is exercised by the real 2020 files. The probe on
  2020-01-01 decodes with both link indexes.

## Missing values

- `_FillValue` 65535 (missing seconds) is kept in place, so samples stay
  aligned to the UTC second. The index records `fill_count` per sample.
- Probes:
  - 2020-01-01: 0 fill;
  - 2022-09-29: 1 fill;
  - 2025-04-07: 18.2% fill, the GOES-16 hand-over day, which is not on the
    weekly rule.
- Day policy, the same in build and verify. A day is dropped if:
  - more than 50% of its values are fill, or
  - it has fewer than 10 distinct valid values.
- Dropped days are logged in `filtered/<id>/ingest_stats.json`. No substitute
  day is taken.
- Index `min`, `max`, `distinct_valid` and `off_lattice_count` exclude fill.

## Files

- `files.tsv`: pinned date, filename, byte size and SHA-256 for all 275
  files (hashes taken from the first driver download, 2026-12-21).
  `check-downloads` also writes every observed hash to
  `downloads/<id>/observed_sha256.tsv`.
- `discover.sh`: maintainer tool that re-derives `files.tsv` from the monthly
  listings plus HEAD sizes. It fetches metadata only.
- `download.sh`:
  1. self-test;
  2. one-byte liveness probe;
  3. re-fetch the listings and check that every pinned name is still listed;
  4. resumable curl passes into `.part` files;
  5. size and hash check, then promote;
  6. full semantic decode of every file.
- `build.sh`, `verify.sh`, `scripts/sgps_sac.py`,
  `scripts/verify_sgps_sac.py`, `scripts/selftest_sgps_sac.py`,
  `scripts/h5lite.py`.

## Breadth pre-check

An early Strict v2 run on three probe days (2020-01-01, 2022-09-29,
2025-04-07) gave verdict STRONG. The nearest family was
`cpk_2021_scan_angle_i16` at fdist 0.56.

Strict v2 on the full 274-sample build (2026-12-21) also gave verdict STRONG.
The nearest family is `bbbc021_microscopy_u16` at fdist 0.89 (d_bf 1.51), then
`ndbc_missingmask` at 1.03. Best depth-3 ratio is 16.9x, top op
`zl.delta_int`, production gap -0.21%, mode share 0.21. There are no fill,
interleave or sibling warnings.
