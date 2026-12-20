# EarthScope TA STS-2 G3 mass position (VM1) int8 development

## Outcome

Accepted `earthscope_ta_q330_sts2_mass_position_vm1_i8`. It is the mass (boom) position of mass 1 of a Streckeisen STS-2 G3 broadband seismometer, from USArray Transportable Array stations. The Quanterra Q330 records it on channel `VM1` (empty location code, 0.1 sps, 10 counts/V). Each sample is one complete 2013 station-year, stored as native signed counts in int8.

The signal is the low-frequency feedback voltage that keeps the proof mass centred. It drifts slowly with vault temperature and tilt, dithers ±1 count, and steps when the mass is recentred.

The quantity is new to the corpus at every width, so it is labelled `new_quantity`. It shares a network, archive, datalogger, rate and year with the accepted `earthscope_ta_q330_soh_supply_voltage_vep_u8`. That recipe collects the datalogger supply-bus voltage, which is unsigned and has a diurnal charge cycle. This one is a different physical sensor and signal, at fdist 0.67 from VEP in the scout probe.

## Source and rights

- Data: NSF EarthScope (formerly IRIS DMC) fdsnws-dataselect, one request per station-year: `net=TA&sta=<sta>&loc=--&cha=VM1&starttime=2013-01-01&endtime=2014-01-01`.
- Station metadata: fdsnws-station text listings for BHZ and VM1 in 2013.
  - The BHZ listing has 693 epochs, 310 of them "Streckeisen STS-2 G3/Quanterra 330 Linear Phase Co".
  - The VM1 listing has 659 epochs, all at 10.0 counts/V and 0.1 sps.
- Selection: all 109 stations with exactly one 2013 STS-2 G3/Q330 BHZ epoch and exactly one standard VM1 epoch, both spanning the year, are pinned in `selection.tsv` (`061Z` .. `Z54A`).
  - `check-station` re-derives this set from the listings at download, build and verify time.
  - Excluded: STS-2.5, STS-4B, CMG-3T, Trillium, 330HR and Below-100 stations, and the sibling masses VM2/VM3.
- Download: 109 of 109 fetched, with 0 no-data and 0 invalid payloads. The miniSEED totals 398,284,800 bytes.
- License: CC BY 4.0.
  - The EarthScope/GAGE data-license page (June 12, 2025 notice) says: "all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)". It names GAGE and SAGE.
  - TA was operated by IRIS for EarthScope/SAGE. This is the same basis as the accepted VEP, Hyperion, PB and 4P recipes.
  - `download.sh` re-checks the license text.
- Citation: doi:10.7914/SN/TA.

## Shape and conversion

- Natural record: one station's VM1 stream over calendar year 2013, at most 3,153,600 values at 0.1 Hz.
- Decoding: a pure-stdlib miniSEED 2.4 parser and Steim2/Steim1 decoder, shared with the VEP recipe, with an X0/Xn check on every record. Stream ID, encoding, word order and rate pair are asserted. The rate pairs are -10/±1 for 4096-byte records and -32759/3276 for 512-byte telemetry records.
- Assembly: records are sorted by time and overlaps de-duplicated (0 occurred). Data are trimmed to 2013 UTC. Gaps are concatenated without fill, and segment count, gaps and gap-seconds are recorded per sample.
- Range: any decoded value outside -128..127 is fatal.
- Quality policy: a station-year is kept only if all of these hold:
  - at least 90% complete;
  - at least 8 distinct values;
  - mode share below 0.60;
  - under 5% of values on the -128/-127/127 rails.
- Output: counts are written as int8 (two's complement) with no scaling.

## Accepted output

- Pinned station-years: 109
- Rejected: 3, all for completeness (121A 0.5845, D50A 0.8908, J52A 0.8940)
- Primary samples: 106, in one series, `ta_sts2_mass_position_vm1_counts_i8`
- Primary values: 331,850,269
- Primary bytes: 331,850,269
- Minimum sample: 2,855,445 values (Z41A)
- Median sample: 3,153,600 values
- Maximum sample: 3,153,600 values
- Completeness: 0.905 to 1.0; 60 samples are 100% complete
- Segments: 13,765 in total, median 1, maximum 5,695 (T52A); 61 samples are a single segment
- Value range: -128 to 121 overall
- Distinct values per sample: 10 to 164, median 66.5
- Dominant-value share: 3.9% to 43.9%
- Rail fraction: at most 0.000236
- Zero first differences: 92.2% to 96.0%, median 94.7%
- Whole-corpus xz -9 ratio: 0.0228, as reported by the builder
- Aggregate decoded SHA-256 (samples concatenated in sample_path order): `6effd21ce9a804876814276851261a1303d6494823c16ec88ecd19f25296d4c2`

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: re-run by the judge, exit 0. 106 samples verified byte-for-byte against an independent re-decode of all pinned sources, every index field matches, and manifest totals match.
- Independent decode: a separate struct-based Steim1/2 decoder written by the judge reproduces the stored bytes exactly for 061Z, J46A, T52A and N23A. These cover mixed 512/4096-byte records, pure 4096-byte records, a 5,695-segment station and a 512-byte-only station.
  - All 5,694 T52A gaps are whole multiples of 10 s, with no overlaps. They are genuine telemetry dropouts, not timing artefacts.
- Value distribution:
  - Across all 106 samples, first differences are 0 in 94.6% of steps and ±1 in 5.4%; |d| ≥ 2 occurs in 8.7e-6 of steps.
  - Weekly medians show slow drift with recentring jumps, for example J46A 37 → -1 → 41 and L44A -28 → +30 → +1.
  - Many stations peak at exactly +51 or -50, but this is not a saturation plateau: value 51 occurs only 1,804 times in 332 M values.
  - No fill value: the largest share of any single value across the corpus is 2.4%.
- Width honesty: the Q330 mass-position field is 8-bit. -128 occurs exactly, and nothing is widened.
- Low entropy: best_bf is 39.3. The judge checked this against the Strict v2 8-bit library, where 105 of 618 families have best_bf ≥ 39. This is a genuinely compressible physical signal, not degenerate material.
- Rights: the judge read the CC BY 4.0 text in the downloaded license page. No credentials appear in any script, and there is no personal data.
- Novelty:
  - novelty.py terms and breadth keys match no other family.
  - The only same-archive families are VEP and Hyperion, which collect different channels and quantities. Found by manual grep, because `novelty.py --url` crashes on a malformed corpus URL.
  - Strict v2 verdict is STRONG. Nearest is `local:ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8` at fdist 0.4796, gap_pct -0.71. No redundant, sibling, fill or interleave flags.
- Nit, documentation only: the manifest's `dataselect_station_years.size_bytes` estimate is 381,000,000. The realized miniSEED is 398,284,800 bytes, and the README states that figure.
