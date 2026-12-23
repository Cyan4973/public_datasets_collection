# DWD ICON global convection-level heights (HTOP_DC, HBAS_CON) uint16 development

## Outcome

Accepted `dwd_icon_global_nwp_convection_level_heights_codes_u16`. It holds two primary series of native GRIB2 16-bit packed codes, one complete global field of the DWD ICON global model per sample:

- `htop_dc_codes_u16`: HTOP_DC, the height above MSL of the top of dry convection (GRIB2 0/6/196).
- `hbas_con_codes_u16`: HBAS_CON, the height above MSL of the convective cloud base (GRIB2 0/6/26).

Both quantities are diagnosed on the model's discrete half-level heights. Each field is a mosaic of a few dominant level values (for example 409.0 m and 530.8 m over the ocean) with terrain-following variation over land. Strict v2 rates this regime STRONG against every wired family (nearest fdist 0.545 and 0.447).

This family is distinct from the accepted `dwd_icon_global_nwp_significant_weather_ww_codes_u8` recipe. That recipe uses the same model, grid and server, but a different parameter (WW, a categorical WMO 4677 code) from different files, at 8 bits.

## Source and rights

- Source: DWD Open Data Server, `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/{HTOP_DC,HBAS_CON}/r/<run>/s/PT<hhh>H00M.grib2`, anonymous HTTPS.
- Window: the four consecutive runs retained at download time, 2026-12-22T18, 2026-12-23T00, 06 and 12 UTC. The window rolls (about 24 h), so the exact objects cannot be fetched again. Each of the 92 files is pinned by URL, size and sha256 in `downloads/<id>/sources.tsv` and repeated in every `samples.jsonl` row.
- License: CC BY 4.0. `opendata.dwd.de/README.txt` points to the DWD legal notice, which states that all open spatial data, defined as any location-related weather and climate information, "may be re-used under the Creative Commons licence conditions CC BY 4.0 providing the source is acknowledged". The accepted WW recipe relies on the same basis. Attribution: Deutscher Wetterdienst.

## Shape and conversion

- Natural record: one GRIB2 message per file, holding one complete global field of 2,949,120 cells on the R03B07 icosahedral grid in native ICON cell order.
- Steps: every 12 h, 0..+180 h for the 00/12 UTC runs and 0..+120 h for the 06/18 UTC runs.
- Layout checks: the GRIB2 sections are walked with pure stdlib, and the layout is asserted on every file:
  - centre 78;
  - grid template 3.101, numberOfGridUsed 26, grid UUID `a27b8de618c411e4820ab5b098c6a5c0`;
  - product template 4.0 with the parameter's category, number and surfaces;
  - reference time equal to the run, forecast time equal to the step;
  - template 5.42 with 16 bits, D = 0, CCSDS flags 0x0e, block 32, RSI 128;
  - no bitmap.
- Decoding: section 7 is decoded with the WW recipe's pure-Python CCSDS 121.0-B decoder (`aec.py`, imported) to the stored integer codes X, where Y = R + X·2^E. There is no unit conversion, requantization or re-basing.
- HBAS_CON lattice: R = -500 m, E = -2, fixed in all 54 messages. Code 0 (Y = -500 m) is DWD's native encoding for "no convective cloud", kept as is: 56.7–61.4% of cells per field, 59.9% series-wide.
- HTOP_DC lattice: DWD sets R to each field's minimum. A 1 KiB header census of the 54 candidates found 38 messages at the modal R = -347.1578 m (0xc3ad9433) and 16 at six other values, all valid at 12 UTC. Only the modal-R messages are fetched, so the series has one lattice and covers valid times 00 UTC (16 fields), 06 UTC (11) and 18 UTC (11). Re-basing the other 16 would have been a remap, and the R offsets are not even multiples of 1/8 m.

## Accepted output

| series | samples | values | bytes | distinct codes | top codes |
| --- | ---: | ---: | ---: | ---: | --- |
| htop_dc_codes_u16 | 38 | 112,066,560 | 224,133,120 | 56,733 | 2777 (0 m) 19.1%, 7024 13.3%, 6049 12.8% |
| hbas_con_codes_u16 | 54 | 159,252,480 | 318,504,960 | 44,140 | 0 (no conv.) 59.9%, 3636 8.4%, 4123 6.6% |
| total | 92 | 271,319,040 | 542,638,080 | | |

- Sample size: 2,949,120 uint16 values (5,898,240 bytes) for every sample.
- Downloaded: 92 GRIB2 files, 323,230,378 bytes on disk including listings and census.
- Strict v2: STRONG.
  - htop_dc: best_bf 5.171, top op zl.delta_int, gap -0.44%. Nearest `nvidia_orca_bistro_dds_bc1_basecolor_endpoint_rgb565_u16` at fdist 0.545 (c_top3 0.204, not a clone).
  - hbas_con: best_bf 6.908, top op zl.sparse_num, gap -8.5%. Nearest `tr_ood:whole_body_pet_activity_u16` at fdist 0.447.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

Caveats: samples within a run are 12 h apart and runs overlap in valid time; HTOP_DC has no 12 UTC valid times; a re-download collects a different window, and the manifest counts must then be reset. A few README paragraphs still quote planning-probe figures (for example "57-59%" and "~13% plateau"); the realized-build paragraph and the manifest carry the correct numbers.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings. 92 samples, 542,638,080 bytes, median 2,949,120 values.
- `bash staging/<id>/verify.sh`, run by the judge: PASS. All 92 samples were re-derived byte-identical by `verify_ww.aec_decode`, a second decoder (byte-window bit reader) independent of `aec.py`. The modal-R census (`c3ad9433` ×38 plus 16 others) was re-derived. Runs are consecutive, step lists complete, and index R/E/D, sha256 values and manifest totals match.
- Standalone check: a section-7 walk plus `verify_ww.aec_decode` on `HTOP_DC_2026122306_PT060.grib2` took 2.41 s, gave 2,949,120 values, and matched the stored sample byte for byte. This also settles the low CPU figure from `time`: the decodes ran in pool workers whose CPU time isn't counted.
- `build.sh` / `icon_conv.py build` reads only `sources.tsv` and the local grib files, re-checking each sha256, and does no network I/O. No credentials in any script.
- Bytes, inspected with array/struct on 5 samples per series:
  - Physical ranges: HTOP_DC -347..7,377 m, HBAS_CON -500 (none)..14,283 m.
  - Both series share the half-level heights 409.0 m and 530.8 m.
  - About 67–70% zero neighbour deltas in cell order.
  - Pairwise identical cells: 0.29–0.33 (HTOP_DC) and 0.45–0.52 (HBAS_CON). Cells constant across the whole series: 1.8% and 3.9%. No near-duplicates.
- Rights: the judge fetched `opendata.dwd.de/README.txt` and the DWD legal notice; the CC BY 4.0 clause covers location-related weather information on the open data server.
- Novelty:
  - `novelty.py --terms HTOP_DC HBAS_CON "dry convection" "convective cloud base" ...` finds only this staging recipe, and finds nothing downstream.
  - `novelty.py --type sim_atmos_field` lists no same instrument line or archive.
  - Manual grep of manifests for `opendata.dwd.de` finds only the WW recipe on the ICON NWP path.
  - Tooling note: `novelty.py --url https://...` crashes with "Invalid IPv6 URL" when it normalizes some manifest URL, and the bare-host form misses existing DWD recipes. Its URL matching is unreliable for now.
