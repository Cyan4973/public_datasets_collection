# USArray Transportable Array (network TA, NSF EarthScope/SAGE, CC BY 4.0): Streckeisen STS-2 G3 Seismometer Mass (Boom) Position, Channel VM1, as Recorded by the Quanterra Q330 Datalogger in Its Native Signed 8-bit Counts (10 counts/V, so ±12.7 V maps to ±127, and ±127/-128 means a saturated or locked mass), 0.1 sps, One Station-Calendar-Year (2013) per Sample, Int8

- Candidate id: `earthscope_ta_q330_sts2_mass_position_vm1_i8`
- Width: int8
- Quantity: Mass position of the STS-2 broadband seismometer's force-feedback servo for its first mass (VM1). This is the DC offset of the feedback-balanced proof mass, which drifts with temperature and tilt and jumps when the mass is recentred or locked. The Q330 digitises it as signed 8-bit counts at 0.1 samples/s.
- Source: https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=VM1&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01
- Resources: https://service.earthscope.org/fdsnws/dataselect/1/query?net=TA&sta=<STA>&cha=VM1&starttime=2013-01-01T00:00:00&endtime=2014-01-01T00:00:00, https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=BHZ&loc=--&level=channel&format=text&starttime=2013-01-01&endtime=2014-01-01, https://www.unavco.org/data/policies_forms/data-policy/data-license.html
- License: CC BY 4.0
- License evidence: https://www.unavco.org/data/policies_forms/data-policy/data-license.html
- License quote: Effective immediately, all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)
- Natural record: One complete calendar-2013 VM1 time series (0.1 sps) of one TA station whose single BHZ epoch is 'Streckeisen STS-2 G3/Quanterra 330 Linear Phase Composite' and spans all of 2013 (109 such stations in the station service). No concatenation across stations.
- Estimated samples: 100
- Estimated primary values: 315,000,000
- Estimated download bytes: 350,000,000
- Estimated primary bytes: 315,000,000
- Decode path: Use curl against FDSN dataselect for miniSEED, one request per station-year. Decode in pure Python: SEED fixed header, blockette 1000 (encoding 10/11, record length), then Steim1/Steim2 frames using the nibble-coded difference words with X0/Xn checks per record. The values are integer counts. Range-check them to -128..127 (reject otherwise) and write them as int8. A scratch decoder of about 60 lines decoded 12 station-quarters exactly (777,600 values each). The accepted VEP recipe already uses the same Steim2 path.
- Novelty kind: new_quantity
- Measurement type: seismometer_mass_position
- Instrument line: streckeisen_sts2_q330_ta
- Archive collection: service.earthscope.org/fdsnws
- Novelty evidence: novelty.py --terms 'mass position' and --terms VM1 match nothing. --type seismometer_mass_position returns 0. Same network and archive as the accepted earthscope_ta_q330_soh_supply_voltage_vep_u8 and earthscope_ta_hyperion_infrasound_bdf_i32, but this is a different physical sensor (the seismometer's feedback-servo mass offset, not the datalogger's power rail). A Strict v2 probe gate (zlsim.py gate on 12 STS-2 station-quarters, Jan-Mar 2013) returned verdict STRONG. Nearest family: local McIntosh feature_code_u8 at fdist 0.5335 (d_bf 0.295). VEP is at fdist 0.671 (d_bf 1.75). best_bf 44.1, production gap -29.45%. No redundant-series, fill or interleave warnings.
- Homogeneity: One quantity (VM1 boom position), one sensor model (STS-2 G3), one datalogger (Q330 Linear Phase Composite), one scale (10 counts/V), 0.1 sps, one year. VM2/VM3 are symmetric sibling masses and are excluded (one representative). Trillium, CMG-3T and STS-2.5 stations are excluded because their mass-position semantics differ.
- Risks: (1) Sensor or epoch changes during 2013: pin stations whose VM1 and BHZ epochs cover the full year (expect about 100 of the 109). (2) Locked or saturated masses give runs of ±127/-128 at a few stations. Probe mode shares were 0.14-0.57 with no fill warning, but the builder should report per-station mode share. (3) Values are stored as Steim int32 even though the Q330 field is 8-bit: verify the range on every record. (4) Same archive and datalogger line as the accepted VEP family. The bytes are far apart (fdist 0.67), but the judge may raise it as a sibling.
- Probe evidence: Station service: 4,614 TA VM? channel-epoch rows overlap 2013 (Scale 10.0 V, 0.1 sps). 109 STS-2 G3/Q330 stations have a BHZ epoch spanning 2013. dataselect returned HTTP 200 for 12 stations (about 860 KB per station-quarter). Decoded VM1 for Jan-Mar 2013: 061Z -21..-15 (7 distinct values), E48A -10..-9, F51A -31..28 (50), J46A -128..38, R51A -13..52 (66), W53A -127..42 (83); mode shares 0.14-0.57. VM0 returned no data. Strict v2 probe verdict STRONG.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_8bit/scout.20261220_115346_913373.jsonl`).
