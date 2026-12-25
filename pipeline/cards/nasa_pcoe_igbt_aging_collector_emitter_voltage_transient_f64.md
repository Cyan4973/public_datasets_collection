# NASA Prognostics Center of Excellence (PCoE) IGBT Accelerated Aging Data Set (data.nasa.gov, US Government Works): high-speed oscilloscope switching transients of IRG4BC30K insulated-gate bipolar transistors aged by thermal overstress with a square-wave gate signal (Devices 2-5). Series: collector-emitter voltage (timeDomain.collectorEmitterVoltage, V). Each capture has 125,000 points at dt = 8 ns. Values sit on a per-capture 8-bit-scope affine lattice (steps of about 0.0024-0.031 V) and carry 10-decimal rounding artifacts, so 0% are float32-exact. One oscilloscope transient capture per sample, native MATLAB v5 miDOUBLE Float64

- Candidate id: `nasa_pcoe_igbt_aging_collector_emitter_voltage_transient_f64`
- Width: float64
- Quantity: IGBT collector-emitter voltage during accelerated thermal-overstress aging, in volts, captured at 125 MS/s
- Source: https://data.nasa.gov/dataset/insulated-gate-bipolar-transistor-igbt-accelerated-aging
- Resources: https://data.nasa.gov/docs/legacy/IGBTAgingData_04022009.zip
- License: US Government Works (public domain in the US)
- License evidence: https://data.nasa.gov/dataset/insulated-gate-bipolar-transistor-igbt-accelerated-aging
- License quote: "schema:license": "https://www.usa.gov/government-works" (accessLevel: public). "The data set is provided by the NASA Prognostics Center of Excellence (PCoE)."
- Natural record: One oscilloscope transient capture: one element of the 1xN struct array measurement.transient in a device aging MAT file. Its timeDomain.collectorEmitterVoltage is a 1x125000 miDOUBLE array.
- Estimated samples: 700
- Estimated primary values: 87,500,000
- Estimated download bytes: 240,501,751
- Estimated primary bytes: 700,000,000
- Decode path: download.sh: curl -fL -C - with retries for the 240,501,751-byte zip (it 302s to a presigned S3 URL); validate size and PK signature. build.sh: stdlib zipfile opens the members under 'Thermal Overstress Aging with Square Signal at gate and SMU data/Aging Data/Device N/*.mat'. Parse the MAT v5 header, inflate the miCOMPRESSED element with zlib, and walk struct 'measurement' -> 'transient' (1xN) -> timeDomain -> collectorEmitterVoltage (1x125000 miDOUBLE). Emit the doubles little-endian as stored.
- Novelty kind: new_quantity
- Measurement type: power_semiconductor_switching_transient
- Instrument line: nasa_pcoe_power_semiconductor_aging_and_characterization_system_oscilloscope_125msps
- Archive collection: data.nasa.gov/docs/legacy (NASA Ames PCoE prognostics data repository)
- Novelty evidence: novelty.py term searches ('igbt aging', 'mosfet thermal', 'phm-datasets', 'igbt pcoe') found no recipe, registry, ledger or downstream matches. No manifest references data.nasa.gov/docs/legacy. The measurement type power_semiconductor_switching_transient is absent (0 same type, 0 same archive). The nearest relative, mendeley_sns_hvcm_ccl_pulse_waveforms_f32, is a 32-bit klystron-modulator family. novelty.py --url crashed on the data.nasa.gov URL.
- Homogeneity: One quantity, one device type, one rig, and the same 125k-point 8-ns capture format. The scope range varies per capture, so the lattice step varies; unit and quantity stay the same. Exclude the DC-gate file 20080429T135531.mat (different layout) and the A17 april22nd campaign file (100k-point captures, different lot). Only collectorEmitterVoltage is primary. The gate channels are near-constant and should not be emitted.
- Risks: (1) data.nasa.gov is flaky: 30-50% of probe requests returned 503, and HEAD on the presigned redirect returns 403. (2) The transient count (~700) is extrapolated from measured counts (Device2 1 = 110, Device5check = 2) and inflated sizes. (3) Strict v2 clone risk against existing f64 ADC-lattice families, mitigated by low cardinality, held runs and about 10-15x deflate. (4) Verify must reject degenerate or constant captures. (5) Files inflate to about 350 MB each, so stream per element.
- Probe evidence: Range GET returned 206 with a total of 240,501,751 B. The central directory lists 12 MAT members. Inflated heads show measurement.transient is 1x2 in Device5check, 1x110 in Device2 1 and 1x418 in A17, with dt = 8e-09 and 1x125000 doubles. One Device5check capture has 138 distinct values in 2.117-2.808 V, steps 0.0024414064/0.0097656256, and a float32-exact fraction of 2.5e-5 (e.g. 2.6293945391999998). Device2 captures sit on 0.0073/0.03125 lattices. The license field is usa.gov/government-works.

Proposed by the autocollect scout on 2026-12-25 (transcript `.data/pipeline/logs/scout_64bit/scout.20261225_010707_973793.jsonl`).
