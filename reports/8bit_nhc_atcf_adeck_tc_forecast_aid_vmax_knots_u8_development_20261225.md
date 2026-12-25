# NHC ATCF a-deck forecast-aid VMAX uint8 development

## Outcome

Accepted `nhc_atcf_adeck_tc_forecast_aid_vmax_knots_u8`. It collects the forecast maximum sustained wind (VMAX, integer knots) of every objective aid and of the NHC official forecast, from the National Hurricane Center's public ATCF archive a-decks.

This is the first tropical-cyclone forecast-intensity family at any width. The only other NHC recipe, `nhc_slosh_mom_storm_surge_inundation_feet_u8`, holds SLOSH surge-depth rasters, a different product and quantity.

The first judge pass asked for a documentation-only rights repair. The ATCF NOTICE annotates ECMWF data and derivatives in the a-decks as CC BY 4.0. The repair added that layer and left the bytes unchanged.

## Source and rights

- Source: https://ftp.nhc.noaa.gov/atcf/archive/<year>/a{al,ep}NNYYYY.dat.gz. Anonymous HTTPS, file names taken from the yearly directory listings.
- Files: 768 (376 AL, 392 EP), storm numbers 01-49, seasons 2005-2025. Excluded: test/internal numbers aal822005, aal862005 and aal502011, invests, b-/e-/f-decks, and the CP basin.
- Compressed bytes: 565,070,251. Content-Length and SHA-256 are pinned per file in `sources.tsv`.
- License: `LicenseRef-US-Government-Public-Domain AND CC-BY-4.0`.
  - The NWS disclaimer (https://www.weather.gov/disclaimer) says information on NWS servers is public domain "unless specifically annotated otherwise".
  - The ATCF NOTICE (https://ftp.nhc.noaa.gov/atcf/NOTICE, last update 8 Apr 2026) annotates the a-decks: "All ECMWF data and its derivatives in the a-decks are Copyright (c) ECMWF ... published under a Creative Commons Attribution 4.0 International (CC BY 4.0)". The notice was posted with the final data on 2021-06-10, 2022-04-08, 2023-04-20, 2024-05-03, 2025-04-18 and 2026-03-06.
- Kept ECMWF-derived aids: TVC*/RVC*/TV15, GFEX, HCCA, FSSE, SHPE/DSPE/LGME, TBDE/TBME/TBSE, HWFE/GFDE variants and RYOC/MYOC, 2,709,473 points in total. They carry the ECMWF attribution in `citation`.
- Excluded for every season by one fixed full-match list: direct ECMWF (deterministic, ensemble, AIFS), UKMO, CMC, JMA and Google DeepMind/GraphCast aids. They make up 13,607,533 unique points.

## Shape and conversion

Each natural record is one storm's a-deck file, and each sample is that file's kept VMAX values in stored order: by DTG, then aid block, then TAU. Processing steps:

1. Gunzip the file and split each line on commas.
2. Skip lines with fewer than 9 fields, a non-10-digit DTG, or a non-integer TAU or VMAX. None occurred in the realized build.
3. Skip VMAX outside 0..255, never clip it: 160 lines, mostly COAL. Drop an aid entirely from a storm when more than 5% of its lines there are out of range: 255 lines, COAL in 2006 al08-10.
4. Drop excluded aids.
5. Keep the first line of each (DTG, TECH, TAU) key. This removes 5,333,694 repeat lines, mostly the RAD 50/64 radii rows; 75 repeats had a conflicting VMAX, and the first value was kept.
6. Write VMAX unchanged as uint8.

0 is the stored value of track-only aids and is kept (global share 0.172). The 5-kt aids (OFCL/CARQ) and 1-kt aids share unit and scale.

## Accepted output

- Source lines: 47,402,399
- Primary samples: 768 (AL 376, EP 392; 30-52 per season)
- Primary values: 27,146,376
- Primary bytes: 27,146,376
- Minimum sample: 64 values (aal212005, baseline aids only)
- Median sample: 27,806 values (gate's two-middle-value median: 27,766)
- Maximum sample: 151,175 values
- Samples below 1,000 values: 2
- Range 0..250, 220 distinct values, zero share = mode share = 0.1716
- Kept aid codes: 494
- Aggregate decoded SHA-256 (samples in index order): `c870ee8fdd23c31c422ddbcd94fe4081ce09c2e43e02c6ab90a2c969adb67ea9`
- `samples.jsonl` SHA-256: `303e1dfadc48f70623073f6e1fd62201768c6cfa3ff57777a9a430fbb0014aff`
- Strict v2: OK. best_bf 2.10 (top op `zl.sparse_num`), gap -3.81%. The nearest family is `knmi_uurgeg_hourly_visibility_vv_code_u8` at fdist 0.348, d_bf 0.078 and c_top3 0.102. There are no redundant, sibling, fill or interleave warnings.

## Judge checks

- `gate.py` passed with no warnings.
- I re-ran `verify.sh` myself (rc=0, "verify ok"). It checks the pinned SHA-256 of all 768 inputs and re-derives every sample byte for byte with an independent parser.
- I wrote my own csv.reader parser in /tmp. It matched 9 storms spanning 2005-2025 and both basins byte for byte. The values are plausible knots trajectories with documented runs of 0. No two samples share a 2,000-byte prefix. Per-storm zero share is at most 0.414.
- `build.sh` and `verify.sh` make no network calls, and no script contains credentials.
- I re-fetched the ATCF NOTICE (32,603 bytes, Last-Modified 2026-04-08) and the NWS disclaimer. The only rights annotations are the six ECMWF CC BY 4.0 blocks, and the manifest quotes them verbatim.
- I reproduced the 2.71 M ECMWF-derived point total from `build_stats.json`.
- On the builder's open point (UKMO members inside NHC consensus aids): `nhc_techlist.dat` lists TVCN/TVCE/GUNA/TCON as track consensus. A 128-file scan shows TVCA/TVCE/TVDG/TCON/TCOA/TCOE at 100% VMAX 0, TVCN at 96% and GUNA at 83%. So almost no UKMO-influenced intensity is kept, and what is kept is an NHC computation published without annotation.
- `novelty.py` was run through a tolerant /tmp wrapper because the tool crashes on another recipe's URL. Only this staging recipe matches the URL, the type/instrument/archive keys return 0 matches, and nothing downstream matches.
