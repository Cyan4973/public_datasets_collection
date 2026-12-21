# R2R SBE 911plus CTD ECO-AFL fluorometer A/D codes (uint16): development

## Outcome

**Accepted:** `r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16`.

- **Material:** the native 12-bit A/D code of the WET Labs ECO-AFL/FL chlorophyll-fluorometer channel, decoded from raw Sea-Bird SBE 911plus `.hex` cast files deposited with the Rolling Deck to Repository (R2R).
- **Natural record:** one cast file per sample, every 24 Hz scan, in scan order.
- **Novelty:** this is the corpus's first in-situ fluorescence ADC series. The related families are all different:
  - `argo_gdac_ctd_profiles_f32`: calibrated temperature, salinity and pressure.
  - `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32`: SBE 16plus temperature, conductivity and pressure frequency counts.
  - The accepted R2R gyro, winch, magnetometer and gravimeter recipes: other device types.
  - The Sentinel-3 OLCI chlorophyll raster: u8 satellite product.

## Source and rights

- **Source:** the R2R fileset API, `device_type=ctd`.
  - It lists 4,024 filesets, of which 3,685 are raw SBE 911plus in format 100073.
  - 1,065 of these resolve by 303 redirect to Globus HTTPS BagIt tarballs.
- **Selection** (`discover.sh`, metadata probes only):
  1. bag-info license gate;
  2. first-XMLCON ECO-AFL screen;
  3. 10-150 MB size window;
  4. first and last bag per vessel.
  - Result: 31 bags, 1,335,690,568 pinned bytes.
- **License:** set per fileset by the `R2R-License` field of each bag's `bag-info.txt`.
  - 17 bags: "Creative Commons - Public Domain Mark 1.0".
  - 14 bags: CC0 1.0 Universal (two wording variants).
  - `download.sh` checks this field from a 64 KB range GET before each fetch, and again on the full bag.
  - The 651 CC BY-NC-SA bags found in discovery are excluded.
- **Integrity:**
  - exact Content-Length;
  - pinned md5 of `tagmanifest-md5.txt`, which pins `bag-info.txt` and `manifest-md5.txt`;
  - md5 of every payload member;
  - Payload-Oxum.
- **Citation:** the fileset DOI `10.7284/<fileset_id>`.

## Shape and conversion

- **Scan layout:** each `.hex` data line is one scan.
  1. 5 frequency words of 3 bytes;
  2. 4 voltage words of 3 bytes, each holding two 12-bit codes;
  3. optional SPAR, NMEA and scan-time fields;
  4. the pressure-temperature/status/modulo word.
- **Channel location:** the ECO-AFL voltage channel `v` is the XMLCON `<Sensor index>` of `FluoroWetlabECO_AFL_FL_Sensor` minus 5.
- **Decode:** the code is the high 12 bits (`v` even) or the low 12 bits (`v` odd) of the 3 bytes at offset `15 + 3*(v//2)`.
- **Storage:** the code is stored unchanged as little-endian uint16, with no volt or chlorophyll conversion and no clipping.
- **Supported layout:**
  - unsuppressed frequency and voltage words;
  - `ScansToAverage = 1`;
  - expected bytes-per-scan computed from the XMLCON flags, and it must equal the `.hex` header value.

**Cast drops** (each recorded with its reason in `cast_decisions.tsv`), out of 1,639 `.hex` files:

| Reason | Casts |
|---|---|
| One code covers 80% or more of scans (incl. KM2408 from ctd8 on, whose channel reads one constant) | 111 |
| Fewer than 8 distinct codes (mostly RR1610 dark-floor casts) | 58 |
| `test` in the file stem | 57 |
| Suppressed frequency channels (FK151121 T15B/V15B) | 22 |
| Byte-identical re-saved copies | 3 |
| Other (no or ambiguous XMLCON, no ECO-AFL sensor, bytes-per-scan mismatch, under 1,000 scans) | 6 |

## Accepted output

- Bags: 31, from 17 vessels and 31 cruises, 2011-2026, all contributing samples
- Primary series: `eco_afl_fluorometer_ad_code_u16` (uint16 LE)
- Samples: 1,382 casts
- Primary values: 70,858,642
- Primary bytes: 141,717,284
- Sample size: minimum 2,058, median 32,486.5, maximum 832,626 values (`SR2011_Station7Event8`)
- Value range: 0-4095. Per-cruise median codes are 3,908-4,079; the code is inverted, so the dark level is near the top of the range.
- Largest cruise share: SR2011 with 11.5% of values; then AE2514 8.9%, RR2105 8.3%, HLY2502 8.0%.
- Strict v2: OK.
  - Nearest family: `noaa_rstn_sagamore_hill_rsp_1s_flux_i16`, at fdist 0.1646, d_bf 1.56% and c_top3 14.4%.
  - best_bf is 12.33 vs 12.52, and gap_pct is 3.58 vs 5.81.
  - It is not a clone because fdist is at least 0.15 and c_top3 is at least 10%.
  - There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **Verify:** I re-ran `verify.sh` myself. It passed in 36 s with the same totals.
- **Independence of verify:** `eco_verify.py` uses its own regex XMLCON reader and hex-substring decode.
- **Build locality:** `build.sh` and `verify.sh` use only local tarballs and make no network calls.
- **Bytes:** I read all 1,382 samples with `struct`.
  - Every value is at most 4095.
  - Median top-value share is 0.18, maximum 0.797.
  - Median order-0 entropy is 4.5 bits and median delta entropy 1.3 bits.
  - There are no exact duplicates and no shared aligned 4,096-value windows.
  - The only shared heads are three KM2605 casts that start with a constant 4048 pre-soak run.
- **Channel mapping:** I decoded one odd-channel cast (EN667_11, V1) and one even-channel cast (SR1709 CTD14, V0) by hand, next to the pressure frequency word and the other voltage channels.
  - The ECO channel falls toward the dark level at maximum pressure and shows subsurface fluorescence maxima on both down- and upcast.
  - The neighbouring channels behave as the XMLCON labels them: CStar, altimeter, PAR, O2.
  - The sample bytes match my decode.
- **Licenses:** I read `bag-info.txt` in all 31 bags: 17 PDM and 14 CC0. There are no credentials. Contributor names and emails are not emitted.
- **Novelty:** `novelty.py` crashed on a bracketed URL in another recipe (a tooling bug), so I ran it through a `/tmp` wrapper. Only R2R recipes for other device types, the OLCI satellite chlorophyll raster and the OOI SBE16plus u32 counts are related; none is an in-situ fluorometer channel.
- **Minor residuals (accepted):**
  - About 4 short deck- or bottle-test casts (`ar85-05_dt001/dt003`, `WS25190_btltst2`, 3-5k scans each) slip past the `test` stem filter. They are under 0.02% of values.
  - Rare 0/4095 spikes, consistent with out-of-water or surface transients, are kept unclipped as raw source values.
