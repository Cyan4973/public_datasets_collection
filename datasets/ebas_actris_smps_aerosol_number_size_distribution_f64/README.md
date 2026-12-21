# EBAS/ACTRIS Level-2 SMPS particle number size distributions (Float64)

One primary series, `ebas_smps_pnsd_amean_f64`: the hourly **arithmetic-mean
aerosol particle number size distribution dN/dlogDp (1/cm3)** measured by
Scanning Mobility Particle Sizers (SMPS) at ACTRIS/EMEP/GAW stations, as the
native NetCDF Float64 2-D array `[d_D][time]` (one diameter bin's hourly time
series after another). One sample is one EBAS DOI data file (one station x
instrument x processing period), 46 samples, 38,867,520 values, 310,940,160
bytes.

## Source and license

- NILU THREDDS server, `ebas_doi` tree:
  `https://thredds.nilu.no/thredds/dodsC/ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc`
  (DOI prefix 10.48597, publisher NILU EBAS). Each file is a versioned EBAS DOI
  dataset; the per-sample DOI is in the index (`doi`).
- License: **CC BY 4.0**. Every pinned file carries the global attribute
  `license "https://creativecommons.org/licenses/by/4.0/"` and the variable
  attribute `ebas_data_license "https://creativecommons.org/licenses/by/4.0/"`;
  `download.sh` and `verify.sh` both re-check them. The DataCite records of the
  same DOIs declare `rightsIdentifier: cc-by-4.0`.
- Why not the main `thredds.nilu.no/ebas` catalog the scout probed: of its 109
  SMPS 1h lev2 files only 10 carry a CC BY 4.0 attribute; the rest carry older
  framework data-policy strings (ACTRIS policy PDF, EMEP "fair use", EUSAAR
  protocol). The `ebas_doi` tree re-publishes the same EBAS data with explicit
  CC BY 4.0 and covers many more station-periods.

## How files.tsv was resolved (`discover.sh`, 2026-12-20)

1. DataCite: 7,759 DOIs titled "Measurement of Particle_number_size_distribution";
   latest versions that have parts (HasPart, no IsPreviousVersionOf): 2,970.
2. DAS crawl (2,969 files exist, all CC BY 4.0): 1,852 are `smps` (others:
   dmps 620, v-tdmps 262, v-smps 159, aps 39, tdmps 20, optical 11, tsmps 6).
   Keep explicit `ebas_data_level "2"` plus an `_amean` variable: 305; amean on
   a single `d_D` grid: 254.
3. Per station, greedy non-overlapping time coverage by descending D*T (ties:
   newer revision, then DOI): 182. This removes version duplicates and
   overlapping re-aggregations (e.g. a 10-year file vs its yearly parts). Drop
   fragments under 720 h: 173.
4. **Decimal lattice.** EBAS values are fixed-decimal, but the decimal count
   differs by submission (and EBAS aggregation of 1-dp data produces x.333...
   means). A strided probe slice per file (`[all d][0:stride:T-1]`, ~120 hours)
   gives the max decimal count: 3 dp is dominant (60 files). Within those,
   genuine 3-dp files have 0.88-0.91 of non-zero values using the 3rd decimal,
   while mixed files sit at 0.03-0.73. Keep max decimals == 3 and share >= 0.8:
   **46 files**. Not mixed in: 0-2, 4-6 and 8+ decimal files (e.g. BG0001R
   5 dp, ES 1 dp, FR0027U 4 dp, BE0007R 6 dp) and mixed-lattice files (IT0015U,
   BO0001R, FR0022R 2013-2020, CH0001G 2017 and 2020-2023).

Realized scope (15 stations, 2009-2025): CZ0003R Kosetice 11, CZ0004B
Prague-Suchdol 10, DE0054R Zugspitze 4, DE0043G Hohenpeissenberg 3, DE0056R
Boesel 3, KR0100R Anmyeon-do 3, DE0003R Schauinsland 2, DE0007R Neuglobsow 2,
DE0069B Muelheim-Styrum 2, and one each from CH0001G Jungfraujoch (2018),
DE0002R Waldhof, DE0063K Dresden-Nord, DE0067K Leipzig-Mitte, DE0068B
Leipzig-West, FR0022R OPE. The Czech stations make up 21 of 46 files.
Diameter grids: 28-127 bins (roughly 6-800 nm; per-file grids are written to
`filtered/.../grids/`).
D*T per file: 65,360 to 5,568,696 values, median 621,960.

## Conversion

`download.sh` (curl only, serial) fetches per file the `.dds`/`.das`, the
`d_D` coordinate, the amean array as time hyperslabs of at most 1,048,576
values (`.dods?V.V%5B0:1:D-1%5D%5Bt0:1:t1%5D`; DAP responses cannot resume,
so they are chunked: 62 requests in total), and a 10-hour `.ascii` rendering.
Each DAP2 response is validated: DDS declaration
`Float64 V[d_D = D][time = n]`, dataset path, `\nData:\n`, two equal
big-endian uint32 length words = D*n, exact byte length. Then the file is
re-assembled and the SHA-256 of the pinned probe slice is recomputed; a
mismatch (EBAS reprocessing / drift) is fatal.

`build.sh` re-assembles each diameter row across chunks into the native
row-major `[d_D][time]` order, byte-swaps big- to little-endian bit-exactly
(`array('d').byteswap`), and writes `<station>_<DOI>.f64`. Per-file d_D grids
(nm) go to `filtered/.../grids/<DOI>.json` (not a series). Index rows carry
DOI, station, matrix, instrument name, D, T, time coverage, NaN/zero/negative
counts, finite min/max, decimal histogram and SHA-256.

## Missing values and policy

NaN is the declared `_FillValue`/`missing_value`; EBAS exports invalid or
missing hours as NaN. NaN is **kept in place** so the 2-D geometry stays
intact (probe NaN shares 0-41 % per file, about 11 % weighted overall). `build.sh` and
`verify.sh` both treat as fatal: NaN share > 50 %, < 1,000 finite values,
infinite values, a max decimal count other than 3, or a 3rd-decimal share
under 0.8 on the full array. Zeros (common in the large-size bins) and a few
small negative values are native and kept.

`verify.sh` re-decodes every chunk with `struct` (independent of the build's
byteswap path), byte-compares each sample, cross-checks the first 10 hours of
every bin against the server's ASCII rendering, re-checks the DAS license and
semantics, recomputes the policy and index fields, and checks manifest totals,
floors and the cap.

## Caveats

- OPeNDAP output is generated on the fly, so there is no upstream checksum.
  Drift is guarded by the pinned probe-slice SHA-256 per file (DOI versions
  are meant to be immutable); the full per-sample SHA-256 is in the index.
- The probe-based lattice choice was confirmed on ~120 hours per file; the full
  array is re-checked at build time. A pinned file that fails on the full array
  stops the build rather than being dropped silently.
- Values are EBAS hourly means of 1-20 min instrument scans; a few bins have
  extreme values (e.g. ~1.5e7 1/cm3 in CZ0004B 2014-2015, small-size bins).
  They are kept as published Level-2 data.
- `measurement_type = aerosol_particle_number_size_distribution`,
  `instrument_line = scanning_mobility_particle_sizer_smps`,
  `archive_collection = thredds.nilu.no/ebas_doi`.
