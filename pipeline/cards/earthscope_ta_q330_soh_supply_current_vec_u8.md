# EarthScope USArray Transportable Array (TA) Quanterra Q330 State-of-Health Main Supply Current (VEC, 0.1 Hz, 1000 counts/A = integer mA), One Station-Year (2013) per Sample, UInt8

- Candidate id: `earthscope_ta_q330_soh_supply_current_vec_u8`
- Width: uint8
- Quantity: The Q330 datalogger's main supply current draw, in integer milliamperes (SEED channel VEC, Scale 1000 counts/A, CI unit A, 0.1 sps). It shows quantization dithering between adjacent mA levels plus a two-state load-switching process: about 3% of transitions are clean ±17 mA jumps, from a periodically power-cycled load such as the GPS or comms, superimposed on slower load changes. Probed values run from 47 to 92 mA, with 20-46 distinct levels per month.
- Source: https://service.earthscope.org/fdsnws/
- Resources: https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=VEC&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01&nodata=404, https://service.earthscope.org/fdsnws/dataselect/1/query?net=TA&sta={station}&loc=--&cha=VEC&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00&nodata=404
- License: CC BY 4.0
- License evidence: https://www.unavco.org/data/policies_forms/data-policy/data-license.html
- License quote: Effective immediately, all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)
- Natural record: One TA station's complete calendar-year-2013 VEC stream (0.1 sps, about 3,153,600 values), in stored time order, with gaps handled exactly as in the sibling VEP/VM1 recipes. Natural record kind: station_calendar_year_soh_channel_stream.
- Estimated samples: 100
- Estimated primary values: 315,000,000
- Estimated download bytes: 400,000,000
- Estimated primary bytes: 315,000,000
- Decode path: curl fdsnws-dataselect miniSEED (Steim1/Steim2, blockette 1000), then pure-stdlib SEED record parse and Steim decode. Reuse the parser in datasets/earthscope_ta_q330_sts2_mass_position_vm1_i8/scripts/ta_vm1_mseed.py (I ran it on VEC probes with CHANNEL='VEC'; its sample-rate check has to accept 0.1 sps, as the VEP recipe does). Narrow int32 Steim samples to uint8, and fail the build on any value outside 0..255. Station pinning can reuse the VEP/VCO selection logic: a single standard Q330 epoch spanning all of 2013 (222 of the 651 2013 VEC stations qualify), pinned to about 100 stations.
- Novelty kind: new_quantity
- Measurement type: datalogger_supply_current
- Instrument line: quanterra_q330_soh
- Archive collection: earthscope_fdsnws_ta
- Novelty evidence: VEC is absent from datasets/, staging/, attempts/dataset_status.tsv and pipeline/candidates.tsv. The accepted earthscope_ta_q330_soh_vco_control_u16 manifest explicitly lists 'VEC, VEA, VKI, LCQ, VM2/VM3' as not collected. novelty.py --type datalogger_supply_current --archive earthscope_fdsnws_ta returns 0 and 0. The vocabulary has the siblings datalogger_supply_voltage (VEP u8), seismometer_mass_position (VM1 i8) and gnss_disciplined_oscillator_control (VCO u16), but no supply current. novelty.py --url currently crashes on a malformed recipe URL (a tool bug: 'Invalid IPv6 URL'), so I grepped manifests for VEC by hand.
- Homogeneity: One channel (VEC), one datalogger model (Quanterra Q330, standard epochs only), one network (TA), one year (2013), one unit (integer mA, scale 1000 counts/A, checked in the station text service). No mixing with VEA, VEP or VKI. All probed stations sit on the same integer-mA lattice in a similar 47-92 mA range.
- Risks: (1) Strict v2 versus the sibling VEP u8 (same archive, rate and dithering style). My stdlib proxy stats differ: VEC H0 3.3-3.75 bits, H(x|x-1) 1.7-2.0, delta entropy 2.4, xz 4.3x, with the distinctive ±17 mA telegraph motif. VEP has H0 3.06, H(x|x-1) 1.13, delta entropy 1.67, xz 6.4x and no such motif. Still, no zlsim pre-gate was run. (2) Judges may see a fourth Q330 SOH channel from the same TA pull as a sibling. It is a different physical sensor (load current versus bus voltage), and VM1 went STRONG at fdist 0.67 from VEP. (3) Some station-years may be near-frozen or exceed 255 mA with extra loads. The build should exclude near-constant station-years and fail on >255. (4) Engineering telemetry, but a physical measurement with magnitude meaning, not a flag.
- Probe evidence: fdsnws-dataselect returned live miniSEED for TA.121A VEC 2013-03-01..15 (147 KB, 120,960 values, 34 levels, 52-85 mA) and for January 2013 at E47A (267,840 values, 50-86 mA, 37 levels, H0 3.36), D52A (249,249 values, 47-92 mA, 46 levels, H0 3.75) and 353A (267,840 values, 54-92 mA, 20 levels, H0 2.64). Top delta symbols are 0, ±1 and ±17. The station service lists 651 TA stations with VEC in 2013, 222 with a single epoch spanning the full year (Scale 1000, units A, 0.1 sps). The CC BY 4.0 license page was re-fetched 2026-12-24 and its quote matched.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_221049_367961.jsonl`).
