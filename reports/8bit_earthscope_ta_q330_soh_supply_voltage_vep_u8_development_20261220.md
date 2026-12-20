# EarthScope TA Q330 SOH supply-voltage (VEP) uint8 development

## Outcome

Accepted `earthscope_ta_q330_soh_supply_voltage_vep_u8`. It holds the Quanterra Q330 datalogger's input supply-voltage channel (VEP) from the USArray Transportable Array: one complete 2013 station-year per sample, stored as native integer counts in uint8.

This is the corpus's first 8-bit battery or supply-bus voltage telemetry. Battery-voltage series already exist at other widths (`rwth_isea_home_storage_battery_voltage_f32`, `kollmeyer_panasonic18650pf_drive_cycle_voltage_f64`), so it is labelled new content in a known modality, not a new modality. It shares a network with `earthscope_ta_hyperion_infrasound_bdf_i32` but uses a different channel object and a different quantity.

## Source and rights

- Data: NSF EarthScope (formerly IRIS DMC) fdsnws-dataselect, one request per station-year: `net=TA&sta=<sta>&loc=--&cha=VEP&starttime=2013-01-01&endtime=2014-01-01`.
- Station metadata: fdsnws-station text listing.
  - 659 VEP epochs at 651 stations in 2013, all at 6.66667 counts/V and 0.1 sps.
  - 222 stations have a single standard epoch spanning the whole year.
  - The first 100 in station-code order are pinned in `selection.tsv`, `060A` .. `K48A`.
- Download: 100 of 100 fetched, 0 no-data and 0 invalid. The miniSEED totals 353,439,232 bytes.
- License: CC BY 4.0.
  - The EarthScope facility license page (unavco.org data-license, June 2025 notice) says: "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". It names GAGE and SAGE as such facilities.
  - TA was operated by IRIS for EarthScope/SAGE. This is the same basis as the accepted TA infrasound, PB strain and 4P MT recipes.
  - download.sh re-checks the license text on every run.
- Citation: doi:10.7914/SN/TA.

## Shape and conversion

- Natural record: one station's continuous VEP stream over calendar year 2013, at most 3,153,600 values at 0.1 Hz.
- Decoding: a pure-stdlib miniSEED 2.4 parser and Steim2/Steim1 decoder, with an X0/Xn check on every record. Stream ID, encoding, word order and rate pair are asserted. The 512-byte records carry -32759/3276 = 0.1000031 sps; the 4096-byte records carry -10/±1.
- Assembly: records are sorted by time and overlaps de-duplicated (0 occurred). Data are trimmed to 2013 UTC. Gaps are concatenated without fill, and segment count, gaps and gap-seconds are recorded per sample.
- Quality policy: a station-year is kept only if it is at least 90% complete, has at least 8 distinct values, no value covers 60% or more, and at least 50% of covered days have a daily range of at least 2 counts.
- Output: counts are written as uint8 with no scaling.
- Sibling SOH channels (VEC, VEA, VKI, VCO, LCQ, VM*) are excluded.

## Accepted output

- Pinned station-years: 100
- Rejected: 2, for completeness (D50A 0.8908, J52A 0.8940)
- Primary samples: 98, in one series, `ta_q330_soh_supply_voltage_vep_counts_u8`
- Primary values: 306,732,083
- Primary bytes: 306,732,083
- Minimum sample: 2,868,005 values
- Median sample: 3,153,594 values
- Maximum sample: 3,153,600 values
- Completeness: 0.909 to 1.0
- Segments: 1,220 in total, median 2, maximum 878 (D51A)
- Value range: 60-115 counts overall
- Distinct values per sample: 15-48, median 24
- Dominant-value share: 13.6% to 38.4%
- Zero first differences: 66% to 81%
- Aggregate decoded SHA-256 (samples concatenated in sample_path order): `097784cb34f1a6d506e6146cb70cca3de75c764d8f26ba32ad922c5b6b20c175`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge, exit 0. 98 samples verified byte-for-byte against an independent re-decode of every pinned source, and manifest totals match.
- Independent decode: a separate struct-based Steim2 decoder written by the judge reproduces the stored bytes exactly for 121A, 060A, D51A and EPYK. The four cover pure 4096-byte records, mixed 512/4096-byte records, an 878-segment station and an Alaska/Yukon station.
  - Every first-difference mismatch at record joins has d0=0, a Q330 compression-history reset, not data loss.
- Physical plausibility:
  - The mean is about 83 counts, or 12.4 V.
  - The morning charge ramp at 121A begins about 13 UTC, which is local sunrise.
  - EPYK sits at 75 counts (11.25 V) through the winter and recovers to about 86 counts in summer.
  - Rare values of 103-115 counts (under 0.2% of any sample) look like equalization or charger events.
- Rights: the judge read the CC BY 4.0 text in the downloaded license page. No credentials appear in any script, and there is no personal data.
- Novelty:
  - The measurement type, instrument line and archive collection each match 0 families.
  - No VEP or SOH channel appears in any manifest. Found by manual grep, because `novelty.py --url` crashes on a malformed corpus URL.
  - Strict v2 verdict is OK. Nearest is `tr_ood:chromhmm18_state_u8` at fdist 0.2526, gap_pct +1.63. No redundant, sibling, fill or interleave flags.
- Nit, documentation only: README lists the download as 353,749,238 bytes including listing and license. The download log's `du` gives 353,602,126. The miniSEED figure of 353,439,232 is consistent.
