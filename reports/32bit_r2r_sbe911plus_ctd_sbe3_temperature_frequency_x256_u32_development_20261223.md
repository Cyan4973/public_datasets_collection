# R2R SBE 911plus primary SBE 3plus temperature frequency word (uint32) development

## Outcome

Accepted `r2r_sbe911plus_ctd_sbe3_temperature_frequency_x256_u32`. It holds raw Sea-Bird SBE 911plus CTD casts deposited by U.S. research vessels with the Rolling Deck to Repository (R2R). Each sample is one whole cast (deck soak, downcast, upcast at 24 scans/s). Each value is the native 24-bit frequency count `N` of the primary SBE 3plus temperature sensor, as written by the SBE 11plus deck unit (`F = N/256` Hz). Values are stored unchanged as little-endian uint32.

This family is distinct from the accepted `r2r_sbe911plus_ctd_eco_fluorometer_ad_codes_u16`. That recipe reads the 12-bit ECO fluorometer voltage A/D code, while this one reads the temperature frequency channel. The bag sets are disjoint: no shared fileset or cruise. It is also distinct from `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32`, a 1 Hz SBE 16plus profiler whose temperature is a thermistor A/D count. This is new content in a known modality (`ctd_raw_sensor_counts`), not a new modality.

## Source and rights

- Source: R2R fileset API (`https://service.rvdata.us/api/fileset/?device_type=ctd`). Each pinned `service.rvdata.us/data/cruise/<cruise>/fileset/<fileset>` URL 303-redirects to the R2R Globus HTTPS `<cruise>_<fileset>_ctd.tar.gz` BagIt bag.
- Pinned: 31 bags, 1,302,212,482 tar.gz bytes. For each bag: exact Content-Length, Payload-Oxum, and the md5 of `tagmanifest-md5.txt`, which in turn pins `bag-info.txt`, `file-info.txt`, `manifest-md5.txt` and so every payload md5.
- License, per fileset in `bag-info.txt`:
  - `R2R-License: Creative Commons - Public Domain Mark 1.0`: 18 bags.
  - `Creative Commons - Public Domain Dedication CC0 1.0 Universal`: 12 bags.
  - `Public Domain (CC0 1.0 Universal)`: 1 bag.
- Discovery probed 423 Globus-hosted candidate bags. 277 declare CC BY-NC-SA 3.0 US and are excluded by an exact-string allowlist, checked from a 64 KB range GET before the fetch and again on the full bag.
- Citation: fileset DOI `10.7284/<fileset_id>`.

## Shape and conversion

- **Natural record:** one SBE 911plus `.hex` cast file plus its same-stem `.XMLCON`.
- **Decoding:** each bag tar.gz is streamed twice without extraction. Pass 1 reads the XMLCONs, pass 2 the `.hex` casts.
- **Channel selection:** the primary channel `k` is the lowest XMLCON `<Sensor index>` in 0-4 whose element is `<TemperatureSensor>`; it is 0 in every kept cast.
- **Value:** for every data line after `*END*`, `N = b[3k]<<16 | b[3k+1]<<8 | b[3k+2]`. N is written in scan order with no calibration, resampling or clipping.
- **Required configuration:** `SBE 911plus/917plus CTD`, FrequencyChannelsSuppressed=0, ScansToAverage=1, and the header bytes-per-scan equal to the value computed from the XMLCON flags.
- **Homogeneity gate:** the sensor's own coefficients must place 0 °C at 2.0-4.5 kHz (SBE 3plus band). The minority high-frequency SBE 3 units, at 6.1-6.8 kHz at 0 °C, are excluded.
- **Cast-level drops** (134), listed with reasons in `filtered/.../cast_decisions.tsv`:

| Reason | Casts |
| --- | --- |
| flat 0.5-99.5 percentile span under 2,560 counts | 57 |
| file name contains "test" | 44 |
| fewer than 500 distinct words | 15 |
| fewer than 1,000 scans | 11 |
| byte-identical duplicate | 3 |
| sensor outside the SBE 3plus band | 1 |
| frequency channels suppressed | 1 |
| stuck word | 1 |
| bytes-per-scan mismatch | 1 |

- **Glitch scans:** 2,053 scans (0.0025%) convert to temperatures outside -3..45 °C. They are kept unchanged because no cast exceeds 1%, and each sample's count is recorded as `out_of_window_scans` in the index. They are mostly mid-cast deck-unit zero runs.

## Accepted output

- Bags: 31 (16 vessels, 2011-2026)
- Primary samples (casts): 1,389
- Primary values: 82,143,950
- Primary bytes: 328,575,800
- Minimum sample: 1,008 values
- Median sample: 35,502 values
- Maximum sample: 638,029 values
- Per-cast 0.5-99.5 percentile words: 539,720-1,580,852 (upper byte always 0)
- Global min/max, glitch scans included: 0 / 5,692,131
- Sensors: 29 serials; frequency at 0 °C 2,032-3,382 Hz
- Largest cruise shares: MV1104 10.6%, RR2004 10.6%, AT53-02 9.7%, AR45 9.7%
- Strict v2: OK
  - best_bf 5.356 (zl.range_pack), gap_pct -6.22
  - nearest: `ooi_rs01sbps_sf01a_ctdpf_sbe16plus_raw_counts_u32:ctdpf_temperature_adc_counts_u32` at fdist 0.188, d_bf 0.187, c_top3 0.224 (not a clone)
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself. Exit 0 in 45 s, with an independent byte-exact re-derivation of all 1,389 samples and checks on the manifest totals.
- **Independent decode:** a separate scratch parser decoded word 0 from every `.hex` line of every kept cast and matched the stored bytes in 1,389/1,389 casts.
- **Channel and sensor identity:**
  - XMLCON sensor 0 is a TemperatureSensor in every cast. Sensor 3, the secondary T, is not emitted.
  - The `.hex` header `* Temperature SN` matches the XMLCON serial in every cast, so the coefficients describe the sensor actually wired.
- **Physical plausibility:** temperatures from each cast's coefficients reach -1.67 °C, the seawater freezing point, on Healy and Sikuliaq Arctic casts. The 99.5th percentile peaks at 31.9 °C. Per-cruise medians fit the geography: Walton Smith (Florida) and RR1317 about 27 °C, HLY2201 -0.3 °C.
- **Duplicates and concatenation:** a content-defined 64-word-window hash over all casts found no shared windows between any two samples.
- **Width:** the upper byte is zero everywhere, and typical values of 0.5M-1.6M exceed the u16 range. uint32 is the smallest standard container for the native 24-bit word, as in the accepted OOI 24-bit-in-u32 recipe.
- **Rights:** I read `bag-info.txt` from all 31 local bags; every one declares PDM 1.0 or CC0. Programmatic cross-check: 0 filesets and 0 cruises shared with the fluorometer recipe's `sources.tsv`. No credentials in any script.
- **Novelty:** checked with a patched scratch copy of `novelty.py` (the repo copy crashes on a bracketed manifest URL). Same modality at 32 bits (OOI); same archive at 16 bits (R2R fluorometer); no downstream match.
- **Minor discrepancy:** the builder's summary said 151 drops, but the actual figure is 134, matching the README table. No committed file carries the wrong number.
