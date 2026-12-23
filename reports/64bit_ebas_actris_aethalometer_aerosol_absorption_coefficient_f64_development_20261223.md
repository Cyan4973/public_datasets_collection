# EBAS/ACTRIS AE31 aethalometer absorption coefficient at 880 nm, float64: development report

## Outcome

Accepted `ebas_actris_aethalometer_aerosol_absorption_coefficient_f64`. It has one primary series, `ebas_ae31_absorption_coefficient_880nm_f64`: the hourly arithmetic-mean aerosol light absorption coefficient sigma_ap (1/Mm) at the 880 nm channel of Magee AE31 aethalometers, EBAS Level 2, as native float64 values.

This is a new quantity for the corpus. No aerosol absorption, black-carbon or aethalometer family exists locally or downstream. The same NILU THREDDS `ebas_doi` server is already used by the accepted `ebas_actris_smps_aerosol_number_size_distribution_f64`, but that recipe collects a different component: 2-D SMPS particle number size spectra in 1/cm3. Strict v2 rates it OK; the nearest family is `sensorless_drive_diagnosis_uci:sdd_feat_008` at fdist 0.177 and d_bf 0.25.

## Source and rights

- **Server.** NILU THREDDS OPeNDAP, `https://thredds.nilu.no/thredds/dodsC/ebas_doi/<c1c2>/<c3c4>/<c6c7>/<DOI>.nc`, DOI prefix 10.48597 (NILU EBAS).
- **License: CC BY 4.0.** Every one of the 16 pinned files carries the global attribute `license "https://creativecommons.org/licenses/by/4.0/"` and the variable attribute `ebas_data_license` with the same URL. `download.sh` and `verify.sh` both re-check these. The DataCite records declare `rightsIdentifier cc-by-4.0`.
- **Exclusions.** Two AE31 files with an empty data-license attribute were excluded.
- **Pinning.** OPeNDAP output has no upstream checksum. Drift is guarded by a pinned SHA-256 of a strided probe slice (about 400 hours per file) and by structural checks (DDS declaration, equal XDR length words equal to T, exact byte length).

## Shape and conversion

### Discovery (`discover.sh`, 2026-12-23)

The selection narrows in six steps:

1. DataCite returns 10,461 "Aerosol_absorption_coefficient" DOIs; 2,002 are latest versions.
2. Crawling their DAS finds 1,342 files with the amean variable.
3. Keeping Magee AE31/AE33, Level 2, 1 h, arithmetic mean, 1/Mm and CC BY 4.0 leaves 154.
4. Keeping files with an exact 880.0 nm entry leaves 142.
5. Keeping the 6-decimal lattice regime leaves AE31 42 and AE33 23. Four mis-scaled files (medians around 1000x the site norm) were dropped at this step.
6. Taking AE31 only, with greedy non-overlapping coverage per station and at least 1,000 finite hours, leaves **16 files**.

AE33 is excluded as a different processing chain (DualSpot real-time loading compensation).

### Per-file processing

- **Fetch.** One DAP2 request per file: `V.V[k880:1:k880][0:1:T-1]`, with k880 looked up per file (5 in all 16).
- **Validate.** The DDS must read `Float64 V[<wl_dim> = 1][time = T]`. Both XDR length words must equal T, and the byte length must be exact.
- **Convert.** Byte-swap from XDR big-endian to little-endian bit-exactly. Drop NaN hours (the declared `_FillValue`), counting them and keeping time order.
- **Policy checks.** Build and verify both fail if a file has fewer than 1,000 finite values, fewer than 100 distinct values, any infinity, any |value| above 2000, a maximum decimal count other than 6, or a 6-decimal share below 0.8.
- **Kept as native.** Zero and negative values are kept: EBAS documents them as statistical variation at low concentrations.

## Accepted output

- **Samples:** 16 (one per EBAS DOI data file), from 12 stations: BO0001R, CY0002R, CZ0003R, ES1778R, FI0050R, FR0022R, GR0100B, GR0101R (2 files), IT0004R (4 files), NO0042G, RU0100R, US0008R.
- **Coverage:** 2006-2020.
- **Source hours:** 494,992, of which 114,973 NaN hours were dropped.
- **Primary values:** 380,019.
- **Primary bytes:** 3,040,152.
- **Sample size:** median 16,705.5 values; minimum 3,280 (GR0101R HEZW-44P6); maximum 80,407 (FI0050R 6ZNH-JFD9).
- **Download:** 4,634,425 bytes in 80 requests.
- **Aggregate decoded SHA-256:** `272ecdfdf8ba998efe31dbb6749d0ecef0a418cc934eb77293b8ebd93111c4d9`.

The scope is small (16 samples, about 3 MB), but it is the whole non-overlapping AE31 population on the 6-decimal lattice, so it is limited by homogeneity rather than truncated.

## Judge checks

- **Gate and verify.** Re-ran `gate.py` (PASS, no warnings) and `verify.sh` (verify ok; samples byte-compared against an independent `struct` decode).
- **Bytes, all 16 samples, with `struct`:**
  - Per-file medians range from 0.049 to 8.84 1/Mm.
  - The ×1e6 lattice offset is at most 7.5e-9, so the 6-decimal lattice is real.
  - Float32-exact share is ≤ 0.002, so the values are not widened.
  - 215,044 distinct values in 380,019.
  - The share of values with 4 or fewer decimals is flat across time deciles, so no file splices lattices.
- **Native anomalies, accepted as served:**
  - US0008R (Barrow) sits on a natural quantum of about 0.0047429 1/Mm, with 7,226 distinct values.
  - US0008R also contains one 521-hour constant run at 0.4316, about 1.2% of the sample.
  - RU0100R has 6 isolated single-hour spikes (-197 to 356 1/Mm).
- **Live decode check.** Fetched three small OPeNDAP ASCII hyperslabs at non-probe offsets (UC5J-T2BH t=19595, 8YEW-TUPV t=18781, BQAF-CYMK t=15027). All matched the local binary exactly.
- **Rights.** Grepped all 16 local DAS files for both CC BY 4.0 attributes, and confirmed DataCite cc-by-4.0 for 10.48597/8yew-tupv. No credentials appear in any script, and no personal data is emitted.
- **Homogeneity.** Compared `ebas_method_ref` and `ebas_comment` across files. Originators differ (calibration factor 0.8-1.25, Cref 3.5, various spot areas), but all publish the same Level-2 variable and unit.
- **Novelty.** The repo `novelty.py` crashes on an invalid URL in an existing recipe, so I used a copy in /tmp patched to skip unparseable URLs.
  - The URL check shares the server only with the SMPS recipe, which collects a different component.
  - The terms aethalometer, absorption_coefficient, AE31 and sigma_ap have no other matches.
  - The breadth-key query gives 0 recipes with the same measurement type and 0 with the same instrument line.
- **Volume precedent.** Autocollect has accepted comparably thin families before, e.g. `osf_pmdata_fitbit_versa2_minute_steps_u8` (16 samples, 1.5 MB).
