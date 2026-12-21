# MET Norway Nordic radar-composite precipitation-rate float32 development

## Outcome

Accepted `metno_nordic_radar_composite_precip_rate_f32`: 60 complete frames of MET Norway's 5-minute Nordic weather-radar composite, variable `lwe_precipitation_rate` (mm/h), stored as the publisher's native float32 bit patterns.

- **Neighbours in the corpus.** This is the first radar-composite precipitation grid at 32 bits. The local radar-precipitation families are i16 (`dwd_radolan_rw_precip_i16`, hourly, gauge-adjusted) or u8 (`noaa_nexrad_level3_nids_radials_u8`, `sevir_vil_storm_events_u8`). The nearest 32-bit families are the gauge and model precipitation grids and the Open-Meteo point series.
- **Strict v2.** The verdict is STRONG. The nearest family is `open_meteo_hourly_precipitation` at fdist 0.603, d_bf 0.44, c_top3 0.46. There are no clones, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Source.** thredds.met.no `remotesensing/reflectivity-nordic`, product `yrwms-nordic.mos.pcappi-0-dbz.noclass-clfilter-novpr-clcorr-block.nordiclcc-1000`.
  - It is a PCAPPI mosaic of 28-35 Norwegian, Swedish and Finnish C-band radars on a 1 km Lambert grid of 2134 x 1694 cells.
  - Daily CF-NetCDF files hold 288 frames each.
- **Access.** Anonymous OPeNDAP `dodsC` single-frame binary subsets, each exactly 14,475,715 bytes.
  - `file_list.tsv` pins the date, path, time index, epoch, catalog size and modified stamp, and mosaic nodes. It is itself sha256-pinned in `download.sh`.
- **Licence.** NLOD 2.0 / CC BY 4.0.
  - The catalog page footer reads: "All data is freely available under Norwegian License for Open Government Data (NLOD) and CC BY 4.0 unless other licenses are explicitly referred in the data files."
  - None of the 60 pinned files' DAS carries a licence attribute.
  - The met.no Licensing-and-crediting page confirms NLOD / CC BY 4.0 for data produced by MET Norway.
  - Residual caveat: the page excepts "data produced by partners". The composite is MET Norway's own mosaic, and the SMHI and FMI source radars are themselves CC BY 4.0.
  - Credit: "Data from The Norwegian Meteorological Institute (MET Norway)".

## Shape and conversion

- **Natural record.** One complete 5-minute composite frame (Yc x Xc = 3,614,996 values, row-major). The schedule is fixed: the 15th of every month at 12:00:00 UTC, 2021-01 to 2025-12.
  - The time index is resolved by epoch: t=144 normally, and 131, 22 and 143 on the three days whose time axes have gaps.
  - The 2018-2020 files use the laea grid and are excluded.
- **Parsing.** The DAP2 stream is checked in this order: exact DDS text, then the two XDR count words, then the big-endian f32 array. The time map must equal the pinned epoch, and the Yc/Xc maps must match pinned 1 km grid hashes.
- **Conversion.** The 32-bit words are byte-swapped to little-endian with `array('I')`, with no float conversion. The fill word `0x7cf00000` (9.96921e36) is kept in place, and exact 0.0 means no echo.
- **Values.** They are the producer's Marshall-Palmer Z-R image of quantized dBZ, with 149-239 distinct values per frame. The dBZ step changed upstream:
  - 0.504 dBZ from 2021-01 to 2023-05 (29 frames);
  - 0.38-0.46 dBZ in 2023-06/07/08 (3 frames);
  - exactly 0.5 dBZ from 2023-09 on (28 frames).

  Unit, range, Z-R relation and grid are unchanged throughout.
- **Artefacts.** Published clutter and hail pixels (up to 2544.52 mm/h, at most 46 cells per frame above 200 mm/h) are kept as published.
- **Validation.** Download, build and verify all apply the same fatal rules:
  - any NaN, Inf, negative or -0.0 value;
  - fill fraction outside [0.20, 0.79];
  - any single value covering 80% or more of a frame;
  - fewer than 1000 positive cells or fewer than 20 distinct positive values;
  - a maximum above 1e5 mm/h.

## Accepted output

- Primary samples: 60 (one 14,459,984-byte file per frame)
- Primary values: 216,899,760
- Primary bytes: 867,599,040
- Median sample: 3,614,996 values (all samples equal)
- Value shares: fill 34.29% (74,371,213), zero 53.20% (115,385,931), positive 12.51% (27,142,616)
- Positive cells per frame: 60,724-817,062
- Distinct values per frame: 149-239; 3,442 distinct valid values across the series
- Valid range: 0.0 and 1.48e-4 to 2544.5225 mm/h
- Mosaic nodes per frame: 28-35
- Download bytes: 868,872,427 (60 .dods and 60 .das files)
- Aggregate decoded SHA-256 (samples concatenated in index order): `27c7d8fa3d88da7a1fb1e5fbc18b413f999a94f639acb84e9f24ba4c2e4d9de4`

## Judge checks

1. **Gate.** `gate.py` passed with no warnings.
2. **verify.sh.** I re-ran it and it passed: the self-test covers 7 corruption cases, and the byte-lane comparison proves bit identity with all 60 `.dods` sources.
3. **Build path.** `build.sh` reads only local files. No network calls or credentials appear in build.sh, verify.sh or the scripts.
4. **Bytes, inspected with stdlib struct/array.**
   - The Z-R/dBZ lattice holds for all 60 frames, era by era.
   - The f32 mantissas are full: only the zero word has a zero low half.
   - The fill mask is spatially coherent: Lambert-grid edges, centre covered.
   - About 8-12% of adjacent positive cells are identical, so the field is not blocky or degenerate.
   - The extreme values are isolated pixels.
5. **Width.** The DAS shows both lwe_precipitation_rate and equivalent_reflectivity_factor stored as Float32 with no scale/offset, so f32 is the native width and not a local widening.
6. **Licence.** I fetched the catalog page footer and the met.no licensing page myself, and grepped all 60 DAS files for licence, copyright or restriction attributes: none found.
7. **Novelty.**
   - `novelty.py --terms` matched no recipe, registry, ledger or downstream entry for the archive.
   - `--type/--instrument/--archive` found 0 same-instrument and 0 same-archive entries.
   - The local and downstream 32-bit listings contain no radar precipitation grid.
8. **First download failure.** It came from a 2000 mm/h bound rejecting the published 2544.5 mm/h value. The fix relaxed the bound rather than altering data.
9. **Minor notes.** None of these affect the bytes; none is a repair reason.
   - The README/manifest phrase "lattice differs between files" holds only for 2021-2023; the lattice is fixed from 2023-09 on.
   - The builder's summary misstated the minimum positive cells per frame (actual 60,724, not 139k).
   - The discovery-only resource records a `/tmp` local_path.
