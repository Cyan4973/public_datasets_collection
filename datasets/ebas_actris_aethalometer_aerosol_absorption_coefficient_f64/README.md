# EBAS/ACTRIS Level-2 AE31 aethalometer absorption coefficient at 880 nm (Float64)

One primary series, `ebas_ae31_absorption_coefficient_880nm_f64`: the hourly
**arithmetic-mean aerosol light absorption coefficient sigma_ap (1/Mm) at
880 nm** measured by **Magee AE31 aethalometers** (filter absorption
photometers) at ACTRIS/EMEP/GAW stations, as native NetCDF Float64 values with
NaN hours dropped. One sample is one EBAS DOI data file (one station x
instrument x processing period): 16 samples from 12 stations, 2006-2020,
494,992 source hours, 114,973 NaN hours dropped, **380,019 valid values,
3,040,152 bytes** (realized build; median 16,706 values per sample, range
3,280 (GR0101R HEZW-44P6) to 80,407 (FI0050R)).

## Source and license

- NILU THREDDS server, `ebas_doi` tree:
  `https://thredds.nilu.no/thredds/dodsC/ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc`
  (DOI prefix 10.48597, publisher NILU EBAS). Each file is a versioned EBAS DOI
  dataset; the per-sample DOI is in the index (`doi`).
- License: **CC BY 4.0**. Every pinned file carries the global attribute
  `license "https://creativecommons.org/licenses/by/4.0/"` and the variable
  attribute `ebas_data_license "https://creativecommons.org/licenses/by/4.0/"`;
  `download.sh` and `verify.sh` both re-check them. The DataCite records of the
  same DOIs declare `rightsIdentifier: cc-by-4.0`. Two AE31 files whose
  `ebas_data_license` attribute is empty were excluded.
- Same server, discovery and decode path as the accepted
  `ebas_actris_smps_aerosol_number_size_distribution_f64` recipe, which collects
  a different EBAS component (SMPS particle size spectra).

## How files.tsv was resolved (`discover.sh`, 2026-12-23)

1. DataCite: 10,461 DOIs titled "Measurement of Aerosol_absorption_coefficient"
   (all cc-by-4.0); latest versions with parts (HasPart, no
   IsPreviousVersionOf): 2,002.
2. DAS crawl: 1,342 files have `v_aerosol_absorption_coefficient_amean`
   (all `filter_absorption_photometer`; models PSAP 548, CLAP 294, MAAP/Thermo
   5012 205, AE31 83, AE33 76, other Magee/unset). Keep Magee AE31/AE33,
   `ebas_data_level "2"`, `ebas_resolution_code "1h"`, arithmetic mean, 1/Mm,
   CC BY 4.0 in both license attributes: 154 (AE31 81, AE33 73).
3. Wavelength coordinate (its dimension name varies: `d_Wavelength`,
   `d_Wavelength_d0`, `d_Wavelength_d1`): keep files with an exact `880.0`
   entry; the index `k880` is looked up per file (it is 5 in all 16 pinned
   files, on 6- and 7-wavelength grids): 142 (AE31 74, AE33 68).
4. **Decimal lattice and model.** A strided probe of the 880 nm row
   (`[k][0:s:T-1]`, s = T//400, ~400 hours) shows that the decimal lattice
   is a property of the submission, not the model: 2, 3, 4, 5 and 6 decimal
   files exist for both models, plus 7/8/17-decimal re-aggregated means.
   6 decimals is the dominant lattice. Regime = max decimals 6, >= 85 % of
   non-zero values with exactly 6 decimals, |median| <= 100 1/Mm (this last
   rule drops four mis-scaled files, e.g. GR0002R and IT0004R-2014 with
   medians ~1500 and ~4500 1/Mm, ~1000x the site norm). In this regime AE31
   has 42 files and AE33 23. AE33 instruments use a different processing
   chain (DualSpot real-time loading compensation, different filter tape and
   C factor), whereas AE31 data are loading-compensated offline by the
   originators. So the two models are **not mixed**, and only the dominant
   AE31 model is kept.
5. AE31 only, per station: greedy non-overlapping time coverage by descending
   estimated finite count (T x probe finite share; ties: newer revision, then
   DOI). This removes version duplicates and overlapping re-aggregations
   (e.g. NO0042G: 12 overlapping latest-version files -> 1 file, 2011-2020).
   Drop files with < 1,000 estimated valid hours: **16 files**.

Realized scope: BO0001R Chacaltaya, CY0002R Agia Marina, CZ0003R Kosetice,
ES1778R Montseny, FI0050R Hyytiala (2006-2017, the largest, 104,711 h),
FR0022R OPE, GR0100B Athens-Demokritos, GR0101R (2 files), IT0004R Ispra
(4 files, 2007-2015), NO0042G Zeppelin, RU0100R Tiksi, US0008R Barrow.
Probe medians range from ~0.05 1/Mm (Zeppelin, Barrow) to ~9 1/Mm (Ispra).
Clean sites show many small negative values (Zeppelin ~10 % of probe values).

## Conversion

`download.sh` (curl only, serial) fetches per file the `.dds`/`.das`, the
wavelength coordinate (`.dods?<wl_dim>`), the 880 nm amean row as one DAP2
hyperslab (`.dods?V.V%5Bk:1:k%5D%5B0:1:T-1%5D`, at most 104,711 values or
0.84 MB, so a re-run refetches whole responses; DAP output cannot resume),
and the ASCII rendering of the strided probe slice. Each response is
validated: DDS declaration `Float64 V[<wl_dim> = 1][time = T]`, dataset path,
`\nData:\n`, two equal big-endian uint32 length words = T, exact byte length;
the wavelength at `k880` must be exactly 880.0. Then the SHA-256 of the
pinned probe slice is recomputed; a mismatch (EBAS reprocessing / drift) is
fatal. Expected download: ~4.5 MB in 80 requests.

`build.sh` byte-swaps the row from big- to little-endian bit-exactly
(`array('d').byteswap`), drops NaN hours (time order kept), and writes
`<station>_<DOI>.f64`. Index rows carry DOI, station, matrix, instrument model
and name, wavelength grid and index, time coverage, source hours, dropped-NaN
count, zero/negative/distinct counts, min/max (from the stored float64),
decimal histogram and SHA-256.

## Missing values and policy

NaN is the declared `_FillValue`/`missing_value`; EBAS exports invalid or
missing hours as NaN. NaN hours are **dropped and counted** (`nan_dropped`)
identically in `build.sh` and `verify.sh`, so a sample is the time-ordered
sequence of valid hours. Probe NaN shares are 1-69 % per file. Some files
have long gaps (e.g. IT0004R 2012-2014, ~69 % NaN, ~5,400 valid hours). Zero
and negative values are native: the DAS declares "Zero and neg. values may
appear due to statistical variations at very low concentrations". They are
kept. Both build and verify treat these as fatal: < 1,000 finite values,
< 100 distinct values, infinite values, |value| > 2000 1/Mm, max decimal
count other than 6, or a 6-decimal share under 0.8 on the full row.

`verify.sh` re-decodes every row with `struct` (independent of the build's
byteswap path), re-applies the NaN-drop policy, byte-compares each sample,
cross-checks the probe slice against the server's ASCII rendering (exact
round-trip confirmed on two real files during authoring), re-checks the
wavelength and the DAS license and semantics, recomputes the policy and index
fields, and checks manifest totals, floors and the cap.

## Caveats

- Realized ranges: per-file medians 0.05 (NO0042G) to 8.8 1/Mm (IT0004R).
  RU0100R Tiksi carries a few isolated source spikes (6 values with
  |x| > 50, min -197, max 356 1/Mm) in an otherwise clean-Arctic series
  (p50 0.23, p99.9 14); they are native Level-2 values and kept as served.

- **Small scope:** 16 files and ~3 MB. Within one lattice regime and one
  instrument model the source offers no more non-overlapping AE31 Level-2
  data under CC BY 4.0. AE33 (23 6-decimal files) would roughly double it, but
  it was left out on purpose, as a different processing regime.
- OPeNDAP output is generated on the fly, so there is no upstream checksum.
  Drift is guarded by the pinned probe-slice SHA-256 per file. Two pinned
  files (UC5J-T2BH, 282C-6KYA) were revised in December 2026; their DOI
  versions are what is pinned.
- The lattice choice was made on ~400 probe hours per file. The full row is
  re-checked at build time, and a pinned file that fails on the full row stops
  the build rather than being dropped silently.
- AE31 loading-compensation algorithms differ between originators
  (Weingartner/Virkkula/Collaud Coen variants). All results are published as
  the same Level-2 variable and unit.
- Model filter is the `ebas_instrument_model` attribute. A few AE31-named
  files with an unset model attribute (e.g. FI0096G 2016-2021, NO0042G
  2005-2011, LT0015R) are not included.
- `measurement_type = aerosol_light_absorption_coefficient`,
  `instrument_line = magee_aethalometer_ae31_filter_absorption_photometer`,
  `archive_collection = thredds.nilu.no/ebas_doi`.
