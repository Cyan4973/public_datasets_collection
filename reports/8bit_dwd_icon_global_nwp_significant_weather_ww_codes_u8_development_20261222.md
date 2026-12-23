# DWD ICON global significant-weather (WW) uint8 development

## Outcome

Accepted `dwd_icon_global_nwp_significant_weather_ww_codes_u8`. It contains complete global fields of WW, the significant-weather diagnostic of the DWD ICON global NWP model. WW is a WMO code table 4677 present-weather code per cell. Each sample is one GRIB2 message, i.e. one run at one forecast lead time.

The material is distinct from `dwd_cdc_hourly_present_weather_ww_code_u8`. That recipe holds human-observed station time series. This one holds a model-diagnosed global field on the native icosahedral grid. It is the first DWD NWP output and the first ICON unstructured-grid material in the corpus.

## Source and rights

- **Source:** `https://opendata.dwd.de/weather/nwp/v1/m/icon/p/WW/r/<run>/s/PT<hhh>H00M.grib2`. This is a rolling window of about the last four 6-hourly runs, roughly 24 h.
- **Realized window:** runs 2026-12-22T06, T12, T18 and 2026-12-23T00 UTC. The download ran at 2026-12-23 04:24 UTC.
- **Pinned files:** 50 GRIB2 files, 174,459,269 bytes, each pinned by URL, size and sha256 in `downloads/<id>/sources.tsv`.
- **License:** CC BY 4.0, attribution "Deutscher Wetterdienst".
  - `opendata.dwd.de/README.txt` names the DWD legal notice as the terms of use.
  - The legal notice says: "All open spatial data and spatial data services of the DWD as well as all DWD services that are defined as high-value datasets (HVD) may be re-used under the Creative Commons licence conditions CC BY 4.0 providing the source is acknowledged. Spatial data here includes any location-related weather and climate information offered for access."
- **Reproducibility:** the exact objects cannot be re-fetched once DWD drops these runs. A new run of `download.sh` collects a different window with the same layout. Build and verify reproduce from the pinned local files. This follows the accepted TAIFEX rolling-window precedent.

## Shape and conversion

Each natural record is one GRIB2 message, a full global field of 2,949,120 cells.

**Steps taken:**

| runs | steps | fields per run |
| --- | --- | --- |
| 00 and 12 UTC | +12 h … +180 h every 12 h | 15 |
| 06 and 18 UTC | +12 h … +120 h every 12 h | 10 |

Step 0 is excluded for two reasons: it is packed with E = -10, and the analysis holds only cloud and fog codes.

**Asserted layout.** The pure-stdlib reader fails hard on any deviation from:
- edition 2, centre 78;
- template 3.101 with 2,949,120 points and R03B07 UUID `a27b8de6…`;
- product 4.0 with category 19 / parameter 25, reference time equal to the run, forecast time equal to the step;
- template 5.42 with R = 0, D = 0, 16 bits, CCSDS flags 0x0e, block 32, RSI 128;
- no bitmap and a `7777` trailer.

**Decode and output.**
- Section 7 is decoded by a pure-Python CCSDS 121.0-B (libaec semantics) decoder, followed by per-RSI inverse mapping and the unit-delay predictor.
- Y = X·2^-9 is the WW code. It is written unchanged as uint8 in native ICON cell order.
- Any non-integer value, any code outside the 28-code DWD set, a wrong value count or wrong padding is fatal.

## Accepted output

| | |
| --- | --- |
| Primary series | `ww_codes_u8` (uint8, little-endian, native_numeric) |
| Samples | 50 (4 runs × 15/10/15/10 steps) |
| Values per sample | 2,949,120 |
| Total values and bytes | 147,456,000 |
| Source bytes (pinned) | 174,459,269 |
| Binary scale factor | E = -9 in all 50 fields |
| Distinct codes per field | 25–27 |
| Distinct codes in the collection | 27 of 28 (99 absent) |
| Largest single-code share per field | 0.328–0.355 (code 3) |
| Precipitation codes (≥ 50) per field | 14–16% |

Collection-wide code shares:

| code | share |
| --- | --- |
| 3 | 34.2% |
| 2 | 28.5% |
| 1 | 11.1% |
| 0 | 9.9% |
| 80 | 5.8% |
| 61 | 2.7% |
| 95 | 2.5% |
| 71 | 2.3% |
| 85 | 1.0% |
| all others | < 1% each |

**Strict v2: STRONG.**
- best_bf 7.76 with `zl.delta_int`; production gap -19.98%.
- The nearest family is `gooseex_alice_lidar_point_semantic_class_u8` at fdist 0.334 (d_bf 0.75, c_top3 0.97).
- No redundant series, sibling clones, fill warnings or interleave warnings.

**Minor documentation note.** The README says "174,542,008 bytes downloaded". The actual pinned GRIB2 total in `sources.tsv` is 174,459,269 bytes, which matches the manifest's `size_bytes`. The README figure appears to be a disk-usage measurement.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself and it passes: samples=50, runs=4, 147,456,000 bytes, 27 distinct codes. It re-derives every field with the second in-house decoder and requires byte equality.
- **Reference decode (new evidence):** the builder had no libaec, so I found one locally (h5py's bundled `libaec.so.0.1.4`) and called `aec_buffer_decode` through ctypes on all 50 section-7 payloads.
  - Every payload decodes with rc = 0, consumes all input bytes and yields 2,949,120 16-bit values.
  - Every value is an exact integer after scaling by 2^-9.
  - The resulting codes are byte-identical to all 50 built samples. Decoder correctness no longer rests only on internal consistency.
- **Bytes (stdlib):**
  - Neighbor equality is 0.78, mean run length 4.5–4.8 cells, zlib ratio 6.7–6.9, which is real spatial structure.
  - At the same valid time, cell agreement between different runs is 0.42–0.63. Between consecutive 12 h steps it is 0.41–0.44. Chance agreement from the marginals is 0.23. So the fields are correlated but not duplicates.
- **Scope:** the run and step completeness, the E = -9 for every file, and the pinned byte total all match `sources.tsv` and the manifest.
- **Build inputs:** build.sh and verify.sh use only local pinned files. curl appears only in download.sh. No credentials appear in any script.
- **Rights:** I fetched README.txt and the legal notice myself. The CC BY 4.0 grant covers DWD open spatial data, which includes ICON output. The third-party list (BKG basemaps, EUMETSAT/NOAA satellite data) does not apply.
- **Novelty:**
  - `novelty.py --url` was run through a /tmp wrapper that skips one unparsable recipe URL. It finds same-host matches only (DWD CDC, RADOLAN) and nothing on `weather/nwp`.
  - `--terms` finds only the station WW family. `--type`, `--instrument` and `--archive` return 0 matches each.
  - There is no downstream match; the downstream registry mirrors only the station WW family.
