# EarthScope USArray Transportable Array (TA) Hyperion Microbarometer Infrasound (BDF, 40 sps, EP location) Station-Day Acoustic Pressure Counts, Native Int32 (Steim2 miniSEED)

- Candidate id: `earthscope_ta_hyperion_infrasound_bdf_i32`
- Width: int32
- Quantity: Atmospheric infrasound pressure fluctuations (microbaroms near 0.2 Hz, wind noise, explosions, bolides, thunder) measured by Hyperion IFS-series microbarometers on Q330 24-bit digitizers. Raw digitizer counts, 64704.1 counts/Pa at 0.5 Hz.
- Source: https://www.fdsn.org/networks/detail/TA/
- Resources: https://service.earthscope.org/fdsnws/station/1/query?net=TA&cha=BDF&level=channel&format=text&starttime=2017-01-01&endtime=2017-12-31, https://service.earthscope.org/fdsnws/dataselect/1/query?net=TA&sta=121A&loc=EP&cha=BDF&starttime=2017-03-10T12:00:00&endtime=2017-03-10T14:00:00
- License: CC BY 4.0 (EarthScope Consortium data license, covering data from EarthScope/IRIS-operated facilities such as the Transportable Array)
- License evidence: https://www.unavco.org/data/policies_forms/data-policy/data-license.html
- License quote: all data originating from EarthScope operated facilities will be licensed under the Creative Commons Attribution 4.0 International License (CC BY 4.0)
- Natural record: One station-day of continuous BDF data (40 sps, about 3.456M int32 samples, about 13.8 MB) from one TA station (location EP). Gaps split a day into contiguous segments; keep segments above a minimum length.
- Estimated samples: 20
- Estimated primary values: 69,000,000
- Estimated download bytes: 115,000,000
- Estimated primary bytes: 276,000,000
- Decode path: curl FDSN dataselect per station-day, using station-service text to pick ~20 distinct TA stations with loc=EP, cha=BDF, 40 sps Hyperion in 2017. Pure-stdlib miniSEED 2 parser: fixed header, blockette 1000 (encoding 11 = Steim2, record length 4096, big-endian). Steim2 frame decoding with nibble-coded differences and integration constants. Check the last sample against Xn, as the accepted earthscope_pb/4p recipes already do for Steim. Output little-endian int32 counts. A probe decoder written here decoded 288,000 samples from 2 h at station 121A.
- Novelty kind: new_modality
- Measurement type: infrasound_pressure
- Instrument line: hyperion_microbarometer_q330_ta
- Archive collection: service.earthscope.org/fdsnws
- Novelty evidence: No infrasound/microbarometer/BDF/Hyperion matches in datasets, staging, registry, ledger or downstream (the only 'bdf' term hit is an unrelated EnviDat dendrometer). Measurement type infrasound_pressure is absent from the vocabulary. EarthScope FDSN is already an archive (PB strain, 4P magnetics, DW and XA seismograms), but no family measures atmospheric acoustic pressure.
- Homogeneity: One sensor and digitizer regime: Hyperion microbarometer with Q330 Environmental Processor, location EP, 40 sps, one sensitivity (64704.1 counts/Pa), one year (2017). Exclude the 20 sps 'location 20' channels and any non-Hyperion sensor description.
- Risks: Byte-gate risk is real. Microbaroms (about 0.2 Hz) overlap the oceanic microseism band, so the bytes may sit close to the downstream seismic_waveform_i32 (also Steim int32 geophysical counts). Values use 17-19 bits (probe: -267,280..449,298), so the top byte is sign extension. That beats the rejected OOI hydrophone (16 constant top bits) but is still not full 32-bit. Choose stations and days with real wind and microbarom activity, not quiet DC-dominated ones.
- Probe evidence: The EarthScope station service returns 449 TA BDF channel epochs in 2017 (e.g. TA.121A.EP.BDF Hyperion/Q330, 40 sps, scale 64704.1 Pa). A 2 h dataselect for 121A EP BDF 2017-03-10 returned 466,944 bytes of Steim2 (encoding 11, 4096-byte records), about 5.6 MB per station-day. Decoded: 288,000 samples, min -267,280, max 449,298, bit-length mode 16-17 with tail to 19 bits.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_130606_291753.jsonl`).
