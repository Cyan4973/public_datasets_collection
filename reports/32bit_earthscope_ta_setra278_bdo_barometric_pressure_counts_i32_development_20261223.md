# EarthScope TA Setra 278 barometer absolute pressure counts int32 development

## Outcome

Accepted `earthscope_ta_setra278_bdo_barometric_pressure_counts_i32`: native int32 digitizer counts of absolute surface air pressure.
- Sensor: Setra 278 barometer on the Quanterra Q330 Environmental Processor at USArray Transportable Array stations.
- Stream: network `TA`, location `EP`, channel `BDO`, 40 samples/s.
- Response: `pressure[Pa] = 80000.0 + 0.015 * counts`.

The family differs from the accepted `earthscope_ta_hyperion_infrasound_bdf_i32`, which records zero-mean acoustic pressure from a Hyperion infrasound sensor at the same EP stations. This recipe records absolute pressure level (synoptic drift, semidiurnal tide, gusts, microbaroms) from a different sensor.

Barometric pressure series already exist locally, including two at 32 bits:
- Mars InSight APSS 10 Hz (f32);
- Mars 2020 MEDA barocap raw counts (u32);

and at other widths: NOAA CO-OPS (f64), GDL3pam (u16). Downstream has `ndbc_pres` (64-bit). Novelty is therefore `new_content_same_modality`.

Measured breadth (Strict v2): verdict OK. The nearest family is `earthscope_4p_mt_magnetic_field_counts_i32` LFN at fdist 0.231, d_bf 0.233, c_top3 0.233. Best ratio is 5.59 (`zl.delta_int`), gap_pct −0.33.

One repair cycle made these changes:
- Removed 4 station-days whose counts are not valid pressure:
  - S22A 2019-01-10 at 2626 m, below the sensor's rated floor;
  - J04D 2011-07-27, 91% of values below 0 counts;
  - K50A 2014-01-28 and S56A 2014-02-21, fault-level jitter with sea-level-equivalent pressure of 106–107 kPa.
- Tightened the plausibility window to the rated range of [0, 2,000,000] counts (800–1100 hPa).
- Added an hourly elevation-consistency rule, applied in `decode_day` and recomputed independently by verify.
- Rewrote the manifest and README to match the new index.

## Source and rights

- **Source:** NSF EarthScope (formerly IRIS DMC) FDSN web services.
  - `fdsnws-station` TA BDO response listing (StationXML, `level=response`): 1,065 epochs, 2,101,571 bytes on 2026-12-23.
  - `fdsnws-dataselect`: one anonymous GET per station-day.
  - Network DOI: 10.7914/SN/TA.
- **License:** CC BY 4.0.
  - The EarthScope/GAGE data-license page (notice of June 12, 2025) states that "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)" and names SAGE.
  - TA was operated by IRIS for NSF EarthScope/SAGE.
  - This is the same basis as the accepted TA BDF, TA Q330 SOH, PB strain and 4P MT recipes.
  - `download.sh` re-fetches the page and checks the statement.
- **Download:** 52 miniSEED payloads, 174,870,528 bytes in total (2.7–5.9 MB each).
  - Observed sizes and SHA-256 values are recorded in `observed_pins_2026-12-23.tsv`, and all 52 match the local files.
  - The hashes are not enforced, because the service may repack records.
  - The in-day value count (3,456,000) is pinned and enforced.

## Shape and conversion

**Homogeneity.** Only standard epochs are used. A standard epoch has:
- location `EP`, 40 sps;
- sensor description exactly `Setra 278 microbarometer/Q330 w/Environmental Proc`;
- a response that is only an `InstrumentPolynomial` with coefficients exactly `80000.0` and `0.015`, Pa in, counts out.

1,054 of the 1,065 epochs qualify. Excluded are 4 High Altitude epochs (60000 Pa offset), 6 epochs with slope 0.014999999664723873, and one 800/1.5E-4 epoch. Each pinned day must be covered by exactly one such epoch, with the pinned start and end.

**Selection.**
- 921 stations have a standard epoch of at least 30 days.
- Each station gets one deterministic day placed inside its longest epoch.
- 64 station-days were probed: 14 at stations ≥ 1000 m, and 50 spread over year bins and by elevation rank within each bin.
- 56 passed the probe. 342A was flat-lined, and 7 had no data.
- 4 were removed in review, leaving 52.

**Decode.** Pure-standard-library Steim2 with X0/Xn checks on every record. Each record must be stream `TA.<sta>.EP.BDO`, blockette 1000 encoding 11 with word order 1, at an exact 40 sps.

**Segmentation and QC.**
- Records are joined while each start lies within half a sample of the predicted start.
- Runs are trimmed to the UTC day; runs of at least 1 h are kept.
- Degenerate runs are dropped: constant, fewer than 500 distinct counts, one value above 5%, an identical run over 400 samples, or any count outside [0, 2,000,000].
- A run is also dropped if any full hour's median pressure, reduced to sea level with the standard barometric formula, lies outside [94, 105] kPa.

**Output.** Counts are written unscaled as little-endian int32. Index statistics are computed from the stored words.

## Accepted output

| Item | Value |
|---|---|
| Station-days | 52, all full uninterrupted UTC days, no gaps, overlaps or dropped segments |
| Stations | 52 distinct codes (50 distinct sites: TASM/TASN and TUL1/TUL3 are co-sited on different dates) |
| Coverage | 2011–2020; −3 m (V62A) to 1951 m (Q32M); contiguous US, Alaska, Yukon/BC, Ontario |
| Primary samples | 52 × 3,456,000 values (13,824,000 bytes each) |
| Primary values | 179,712,000 |
| Primary bytes | 718,848,000 |
| Counts | +30,934 to +1,530,153 (80.46–102.95 kPa station pressure) |
| Hourly sea-level-equivalent pressure | 96.8–103.4 kPa |
| Distinct counts per sample | 10,209–133,896 |
| Longest identical run | 7 |
| Max dominant fraction | 0.0005 |
| Max \|Δ\| per sample | 47–10,026 counts (the largest is a wind gust at N19K) |

## Judge checks

- **Gate:** `gate.py staging/<id>` → PASS, no warnings.
- **verify.sh:** ran it myself, exit 0. 52 station-days re-decoded and matched byte for byte, every index field recomputed, manifest totals ok.
- **Separate decoder:** a Steim2/miniSEED decoder I wrote myself reproduced `TA_Q32M_EP_BDO_20170708_seg00.bin` and `TA_L63A_EP_BDO_20140615_seg00.bin` exactly.
- **Payloads:** all 52 match the recorded size and SHA-256 pins, 174,870,528 bytes. download.sh is unchanged since the driver's 56-day run; the current selection is a strict subset.
- **StationXML:** checked myself. 1,054 epochs carry ('80000.0','0.015'), plus the 4 High Altitude, 6 rounded-slope and 1 hPa-unit epochs. The sampled pinned epochs are standard.
- **Bytes:**
  - Count levels convert to a plausible pressure for each station's elevation.
  - The count lattice has gcd 1.
  - The hourly noise structure is physically sensible: per-unit noise floors of ~10–80 counts sd(Δ), and bursty, hour-varying wind noise at the Alaska sites.
  - N19K's largest jump is a coherent ~285 Pa gust excursion, not a glitch.
- **Rights:** read the fetched license page text myself. build.sh, verify.sh and the decoder make no network calls and hold no credentials.
- **Novelty:** ran `novelty.py` URL/terms, `--vocabulary`, and type/instrument/archive. The tool crashes on an unrelated recipe URL (IPv6 parse error), so I ran it through a /tmp wrapper. No BDO or Setra entry exists. Barometric material exists at other widths and on Mars at 32 bits, hence `new_content_same_modality`. The driver's Strict v2 result is OK, with all advisory lists empty.
- **Nits, not blocking:**
  - The README names the TASM/TASN co-siting but not TUL1/TUL3.
  - The [94, 105] kPa sea-level window is a heuristic. It is documented, and no kept day sits near it except S12K at 96.8 kPa.
