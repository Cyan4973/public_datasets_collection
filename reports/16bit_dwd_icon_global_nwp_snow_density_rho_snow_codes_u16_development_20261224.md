# DWD ICON global snow density (RHO_SNOW) uint16 development

## Outcome

Accepted `dwd_icon_global_nwp_snow_density_rho_snow_codes_u16`. It holds one primary series, `rho_snow_codes_u16`. Each sample is one complete global field of the DWD ICON global model parameter RHO_SNOW, the snowpack density of the TERRA land-surface scheme (GRIB2 0/1/61, kg/m³).

The samples are the native GRIB2 template-5.42 16-bit packed codes X, where rho = X·2⁻⁷ kg/m³, stored in native ICON R03B07 cell order.

The material is new to the corpus. No local or downstream family holds snow density. The existing snow material is SWE, depth, grain size, snow-pillow and SnowMicroPen force. The archive is not new: the accepted recipes `dwd_icon_global_nwp_significant_weather_ww_codes_u8` and `dwd_icon_global_nwp_convection_level_heights_codes_u16` use the same server, model and packing template. They use different parameters and different files, so this is a new quantity (`new_quantity`), not a width or slice variant.

## Source and rights

- Source: DWD Open Data Server, `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/RHO_SNOW/r/<run>/s/PT<hhh>H00M.grib2`, anonymous HTTPS.
- Window: the four consecutive runs retained at download time (2026-12-24, 11:20–11:23 UTC):

  | run | steps | fields |
  | --- | --- | ---: |
  | 2026-12-23T12 | 0..+180 h every 12 h | 16 |
  | 2026-12-23T18 | 0..+120 h every 12 h | 11 |
  | 2026-12-24T00 | 0..+180 h every 12 h | 16 |
  | 2026-12-24T06 | 0..+120 h every 12 h | 11 |

- Provenance: 54 GRIB2 files, 34,384,322 bytes. The server keeps only about 24 h of runs, so these exact objects cannot be fetched again. Each file is pinned by URL, size and sha256 in `downloads/<id>/sources.tsv` and in every `samples.jsonl` row.
- License: CC BY 4.0. `opendata.dwd.de/README.txt` points to the DWD legal notice. The notice says all open spatial data, meaning "any location-related weather and climate information offered for access", may be re-used under CC BY 4.0 provided the source is acknowledged.
- Attribution: Deutscher Wetterdienst.

## Shape and conversion

- Natural record: one GRIB2 message per file, one complete global field of 2,949,120 icosahedral cells.
- Pinned layout, asserted on every file; any deviation is fatal:
  - centre 78;
  - grid template 3.101, numberOfGridUsed 26, UUID `a27b8de618c411e4820ab5b098c6a5c0`;
  - product template 4.0, category 1 / number 61, surfaces 1 / 255, generating process 2;
  - reference time equal to the run, forecast time equal to the step;
  - template 5.42, nbits 16, R bit pattern `0x00000000`, E = −7, D = 0;
  - CCSDS flags 0x0e, block 32, RSI 128;
  - no bitmap.
- Decoding: section 7 is decoded with the WW recipe's pure-Python CCSDS 121.0-B decoder (`aec.py`, imported, not copied). The codes X are written as little-endian uint16. There is no unit conversion, requantization, masking, re-basing or tiling.
- Code 0 is the model's no-snow value over ocean and snow-free land. It is kept in place.

## Accepted output

| series | samples | values | bytes | distinct codes (pooled) | top codes |
| --- | ---: | ---: | ---: | ---: | --- |
| rho_snow_codes_u16 | 54 | 159,252,480 | 318,504,960 | 44,761 | 0 (no snow) 87.98%, 25600 (200 kg/m³) 2.15%, 51200 (400 kg/m³) 0.03% |

- Sample size: 2,949,120 uint16 values (5,898,240 bytes) for every sample.
- Per field:
  - 37,888–41,101 distinct codes;
  - zero share 0.8791–0.8803;
  - minimum non-zero code 6400 (50 kg/m³) and maximum 51200 (400 kg/m³) in every field.
- Strict v2: STRONG.
  - Nearest family: `tcia_cmmd_mammography_u16` at fdist 0.89, from whole-file features (d_bf 7.5, not a clone).
  - No redundant series, sibling clones or interleave warnings.
  - The fill warning on code 0 is justified: it is the native no-snow state.
  - The reported best_bf of 16,644 (`zl.divide_by_gcd`) and gap 0.0% come from the centre 1 MiB slice, which is an ocean stretch: 524,281 zeros plus 7 cells at 51200. Whole fields compress 9.9× (zlib -9) and 10.8× (xz).

Caveats:

- Steps 12 h apart within a run are correlated, and runs overlap in valid time.
- The material covers one December day, so a single season state.
- The 200 kg/m³ plateau (about 63.5k cells, constant between steps) is read as glacier/ice-sheet points. This is inferred and not documented by DWD.
- The README and builder summary quote the per-field range as 38,961–41,101 distinct codes and 0.8795–0.8803 zero share. The realized figures above are correct.
- A re-download collects a different window, and the manifest counts must then be reset.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings. 54 samples, 318,504,960 bytes, median 2,949,120 values.
- `bash staging/<id>/verify.sh`, run by the judge: PASS (7.7 s wall, pool workers).
  - All 54 samples were re-derived byte-identical by `verify_ww.aec_decode`, which imports nothing from `aec.py`.
  - sha256 values, index R/E/D, 4 consecutive runs, complete step lists, field policy, duplicates and manifest totals were all checked.
- Standalone decode: a section walk plus `aec_decode` on `RHO_SNOW_2026122318_PT060.grib2` took 0.63 s and matched the stored sample byte for byte.
- Independent header walk with `struct` over all 54 GRIB files: one layout key (disc 0, 0/1/61, surfaces 1/255, 5.42, R `00000000`, E `8007`, D `0000`, 16 bits, bitmap 255, 2,949,120 points).
- `build.sh` (`icon_rho_snow.py build`) reads only `sources.tsv` and the local grib files, re-checking each sha256, and does no network I/O. No credentials in any script.
- Bytes, inspected with array/struct:
  - non-zero mean 212–222 kg/m³, mass at 125–300 kg/m³;
  - gcd 1, all 256 low bytes present, high byte used;
  - zero runs: median 2, maximum 762,307 (a contiguous ocean stretch).
  - Snow-union cells changed between fields:

    | pair | changed | median \|Δ\| |
    | --- | ---: | --- |
    | 12 h steps within a run | 62% | — |
    | same valid time, forecast vs analysis | 57–70% | 23–27 codes |
    | +0 h vs +120 h of another run | 82% | — |

    No near-duplicates.
- Rights: the judge fetched `opendata.dwd.de/README.txt` and the DWD legal notice. The CC BY 4.0 clause covers location-related weather information on the open data server.
- Novelty:
  - `novelty.py --terms 'snow density' RHO_SNOW rho_snow snowpack` matches no registry or downstream entry. The only recipe hits are snowpack substrings in SNODAS SWE, SnowMicroPen force and GPR, all different quantities.
  - `--type sim_snowpack_field` finds no same type, instrument or archive.
  - `--vocabulary` has no snow-density type.
  - `--url` still crashes with "Invalid IPv6 URL" on some other manifest URL. A manual grep for `opendata.dwd.de/weather/nwp` finds only the two accepted sibling ICON recipes, which hold different parameters.
