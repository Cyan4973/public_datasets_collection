# EOT20 ocean-tide constituent amplitude float64 development

## Outcome

`seanoe_eot20_ocean_tide_constituent_grids_f64` is accepted. It holds the final EOT20 release of DGFI-TUM's global empirical ocean tide model, as published on SEANOE.

This is the corpus's first gridded tidal harmonic-constant family. The existing tide-related families are station water-level time series: `noaa_tides_water_level`, `noaa_coops_water_level` and `noaa_stofs2d_glo_adcirc_station_water_level_f64`. Byte-level breadth (zlsim) is OK: the nearest family is `binance_ticker_24hr:binance_quote_volume` at distance 0.0948.

## Source and rights

- Source: SEANOE (Ifremer) record DOI 10.17882/79489, file `85762.zip` (2,330,678,793 bytes).
- Fetched: only the `ocean_tides.zip` member, by resumable HTTP range request.
  - Local header offset 1,124,321,562; 1,206,356,971 compressed bytes.
  - Pinned CRC-32 `918a5225`; 1,207,143,982 bytes inflated.
  - The 1.12 GB `load_tides.zip` member is never fetched.
- Inner zip SHA-256: `6202893166a9d1180060d88dcf0653aced0ed32cf2cf35a18718d40abb4a59bc`. It holds 17 `ocean_tides/<C>_ocean_eot20.nc` members plus one ignored 276-byte macOS AppleDouble entry.
- License: CC BY 4.0.
  - The landing page's schema.org Dataset record declares `"license":"https://creativecommons.org/licenses/by/4.0/"`.
  - The rendered Licence section links the CC BY 4.0 icon.
  - The record's only distribution `contentUrl` is `85762.zip`, labelled as the open-access final version.
  - The NetCDF global attribute `license = None` is an empty field.
- Citation: Hart-Davis et al. (2021).

## Shape and conversion

Each natural record is one constituent's ocean-tide NetCDF4/HDF5 file (netcdf 4.7.4 / hdf5 1.10.6). The 17 constituents are 2N2, J1, K1, K2, M2, M4, MF, MM, N2, O1, P1, Q1, S1, S2, SA, SSA and T2.

**Decoding.** A pure-stdlib HDF5 reader (`h5lite.py`, the same reader as other accepted recipes) verifies every lookup3-checksummed metadata block. It enforces this schema:

- float64 IEEE little-endian
- shape (1441, 2881)
- lat = -90 + 0.125·i and lon = 0.125·j, exactly
- units cm, `_FillValue` 0.0
- a long_name naming the constituent, and a title naming the ocean tide component

It then reads the contiguous `amplitude` array.

**Sample.** Each sample is source rows 192..1248 (lat -66.0..66.0) by all 2,881 longitudes (0..360, including the duplicate wrap column), copied bit-exactly and row-major.

**Exclusions.**
- Poleward rows: SEANOE states that EOT20 covers 66°S–66°N, with FES2014b filling the higher latitudes, so those rows come from a different model.
- Phase (degrees), real/imag (the in-phase/quadrature pair whose modulus is amplitude) and load tides are not emitted.

**Fill.** Land cells keep the source fill value 0.0, so every sample stays a regular raster. All 17 constituents share one land mask, which gives a 27.77% fill share.

**Estuary outliers.** A few dozen published estuary cells are kept as published rather than clipped. They sit at the Amazon/Pará mouth and in the St. Lawrence estuary, with values up to 4,575.7 cm in S1. The README documents them.

## Accepted output

| item | value |
| --- | --- |
| Constituent files validated | 17 |
| Primary samples | 17 (one per constituent) |
| Sample shape | 1,057 × 2,881 |
| Values per sample | 3,045,217 |
| Bytes per sample | 24,361,736 |
| Primary values | 51,768,689 |
| Primary bytes | 414,149,512 |
| Fill share (0.0) | 0.277742, identical in every constituent |
| Aggregate SHA-256 | `1f4546e7f998e60f4f730d65df90f2f151c14bd468a0bb1e99eddec4ee04a974` |

Maxima in cm: 2N2 35.56, J1 20.58, K1 293.3, K2 136.5, M2 496.6, M4 136.5, MF 26.57, MM 38.85, N2 109.4, O1 163.9, P1 1101.8, Q1 31.58, S1 4575.7, S2 3101.3, SA 1361.9, SSA 8.63, T2 2687.7.

Medians of the nonzero values: M2 27.2 cm, S2 10.3, K1 8.9, O1 6.5, N2 6.1, SSA 0.57.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify.** I ran `bash staging/<id>/verify.sh` myself and it passed. For every constituent it decodes the source again and checks:
  - the sample equals the source rows byte for byte;
  - amplitude = hypot(real, imag), worst relative error 2.220e-16;
  - every fill cell has real = imag = 0;
  - 314,154 distinct values in a 1/7 subsample.
- **Independent raw-byte match.** For M4 and SA, a 4 KB probe from the sample occurs exactly once in the raw `.nc` member. The full sample equals the raw file bytes at the implied offset, with the variable starting at 44,123 bytes plus 192 rows. So the output is a contiguous native slice and has no decoder artefacts.
- **Width honesty.** On a 1/97 subsample, 0 of 22,693 nonzero values per constituent have the low 29 mantissa bits zero. These are genuine binary64 values, not promoted float32. No negative zeros or NaN.
- **No derived duplicates.** For related pairs (T2/S2, K2/S2, 2N2/N2, P1/K1, J1/K1, Q1/O1 and others) the spread of log(ratio) is 0.21–1.14. Mean ratios are near equilibrium values (K2/S2 0.29, P1/K1 0.31). No constituent is an admittance-scaled copy of another.
- **Outliers.** I located every cell above 600 cm. There are 64, all in S1, S2, T2, SA and P1, all at the Amazon mouth (~1°S, 51°W) or in the St. Lawrence estuary (~47°N, 71°W). M2 and K1 have none.
- **Polar exclusion.** Excluded row 100 (77.5°S) holds 605 nonzero cells, confirming the FES2014b fill that was dropped for homogeneity.
- **Rights.** I read the license from both the cached and the live landing page. The schema.org licence is CC BY 4.0 and the only distribution is the fetched file.
- **Script safety.** There are no credentials or network calls in build.sh, verify.sh or scripts/. build.sh reads only the local inner zip. The download log of 20261129_230735 shows liveness_ok, inflate_ok and crc32 918a5225.
- **Novelty.** `novelty.py --url/--terms` matched only unrelated time series (water level, OOI bottom pressure, morphodunes PIV) and found no downstream entries. `--type ocean_tide_harmonic_constants --instrument … --archive seanoe` returned 0/0/0. Global float64 model grids already exist, so the label is `new_quantity`, not `new_modality`.
- **Volume.** 17 samples is the complete constituent population. 414 MB are kept from a 1.21 GB targeted fetch, so this is not a thin aggregate.
