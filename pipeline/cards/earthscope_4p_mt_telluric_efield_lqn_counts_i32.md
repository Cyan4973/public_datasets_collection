# NSF EarthScope USArray Magnetotelluric Transportable Array (4P) NIMS Telluric Electric-Field Raw Counts: North-South 100 m Electrode-Dipole Channel (LQN, 1 sps, 40960 counts per mV/km), One Station Deployment per Sample, Native Int32 from Steim2 miniSEED

- Candidate id: `earthscope_4p_mt_telluric_efield_lqn_counts_i32`
- Width: int32
- Quantity: Raw digitizer counts of the north-south telluric (geoelectric) field measured across a 100 m buried non-polarizing electrode dipole by the NIMS long-period MT system. Only the pinned standard 100 m epochs (sensor description '100.0 meters', scale 40960 counts per mV/km) are used, so each count is the same voltage step in every sample.
- Source: https://service.earthscope.org/fdsnws/station/1/query?net=4P&cha=LQN&level=channel&format=text&nodata=404
- Resources: https://service.earthscope.org/fdsnws/station/1/query?net=4P&cha=LQN&level=channel&format=text&nodata=404, https://service.earthscope.org/fdsnws/dataselect/1/query?net=4P&sta={station}&loc=--&cha=LQN&start={epoch_start}&end={epoch_end}&nodata=404, https://www.fdsn.org/networks/detail/4P_2006/
- License: CC BY 4.0
- License evidence: https://github.com/ (see datasets/earthscope_4p_mt_magnetic_field_counts_i32/manifest.toml [license] -> https://creativecommons.org/licenses/by/4.0/ for the same 4P network)
- License quote: The accepted sibling recipe earthscope_4p_mt_magnetic_field_counts_i32 cites CC BY 4.0 for EarthScope MT-TA network 4P data, served by the same service.earthscope.org FDSN dataselect endpoint. The builder should re-quote the 4P network DOI or license page on the EarthScope or FDSN 4P page for the electric channels.
- Natural record: One continuous LQN channel epoch, meaning one roughly 3-week MT station deployment, split only at real data gaps. Each sample is one gap-free segment of 1 sps int32 counts.
- Estimated samples: 50
- Estimated primary values: 75,000,000
- Estimated download bytes: 260,000,000
- Estimated primary bytes: 300,000,000
- Decode path: curl FDSN dataselect miniSEED (Steim2, encoding 11, 4096-byte records), then a pure-stdlib Steim2 decoder (struct; frames, nibbles, X0/Xn integration checks per record), emitting little-endian int32. This decode path is already proven in the accepted 4P magnetic and TA infrasound recipes. I validated a 60-line stdlib Steim2 decoder in /tmp on probe records.
- Novelty kind: new_quantity
- Measurement type: magnetotelluric_electric_field
- Instrument line: NIMS long-period magnetotelluric system, 100 m Pb-PbCl2 electrode dipoles (USArray MT-TA)
- Archive collection: EarthScope FDSN dataselect, network 4P (USArray MT Transportable Array)
- Novelty evidence: novelty.py --terms 4P LQE magnetotelluric matches only earthscope_4p_mt_magnetic_field_counts_i32. That manifest states 'Electric channels LQN/LQE ... are excluded' (different unit, mV/km), and its README says the same. novelty.py --type magnetotelluric_electric_field returns 0 same-type and 0 same-archive-collection matches. Nothing in the registry or ledger mentions telluric, LQN, or electric field.
- Homogeneity: Restrict to the 1,425 LQN epochs listed with '100.0 meters' and scale 40960.0. Exclude the 70, 80, 85, 90, 95, 98, 99 and 101 m dipoles and the 40959.98 epochs. Use one component only (LQN, north-south). The LQE sibling is deliberately left out as a symmetric twin. Same NIMS digitizer, same 1 sps, same unit and lattice across 2006-2018 deployments. Prefer epochs of at least 14 days. The median 100 m epoch is 12.9 days and p90 is 27 days, across 896 stations.
- Risks: (1) Strict v2 versus the accepted 4P magnetic counts, which come from the same digitizer at the same rate. Mitigation: the E-field is far more dynamic. The probe day had 3.46 Steim2 bytes per sample, 43k distinct values, and jumps up to 1.79M counts, compared with smooth fluxgate counts. (2) Spikes and electrode resets produce very large jumps. These are real instrument behaviour and should be kept, not clipped. (3) Some epochs are very short (p10 is 0.05 days). Pin epochs of at least 7 days. (4) The license quote should be refreshed from the 4P DOI page by the builder.
- Probe evidence: Station text query: 1,854 LQN epochs, 1,425 of them at '100.0 meters|40960.0|1.0'. Years 2006-2018. Total about 1.8e9 values across the 100 m epochs. Dataselect 4P CAN05 LQN, 6 h: HTTP 200, 49,152 bytes, Steim2 with 4096-byte records, values -170,540 to 122,873. Dataselect 4P ALW48 LQN 2015-06-20, 24 h: HTTP 200, 299,008 bytes, 86,401 samples, range -870,470 to 2,051,390, 97.0% of values with |v| > 32767, 43,243 distinct values. So the int32 width is genuinely used and the values are not offset-inflated (they cross zero).

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_122819_368626.jsonl`).
