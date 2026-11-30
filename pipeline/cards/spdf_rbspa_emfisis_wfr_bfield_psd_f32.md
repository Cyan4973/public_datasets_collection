# Van Allen Probe A EMFISIS Waveform Receiver Level-2 Spectral-Matrix Diagonal: Search-Coil Magnetic Wave Power Spectral Density (BuBu/BvBv/BwBw, 65 bins 2 Hz-12 kHz, 6 s), Native Float32 CDF

- Candidate id: `spdf_rbspa_emfisis_wfr_bfield_psd_f32`
- Width: float32
- Quantity: Magnetic-field wave power spectral density (nT^2/Hz) from the EMFISIS search-coil magnetometer. A 65-channel log-spaced spectrum every 6 s, one variable per field-aligned axis. Probe: 5.6e-11 to 2.8e-4 (about 7 decades), no zeros.
- Source: https://spdf.gsfc.nasa.gov/pub/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&prefix=spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/2015/, https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/rbsp/rbspa/l2/emfisis/wfr/spectral-matrix-diagonal/2015/rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_20150101_v1.4.3.cdf, https://api.datacite.org/dois/10.48322/be1v-n754
- License: CC0-1.0
- License evidence: https://science.data.nasa.gov/about/license
- License quote: NASA: data from NASA-led missions 'including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero' ... 'There are no restrictions on the usage of these data.' The parent product, DataCite 10.48322/be1v-n754 ('Van Allen Probe A EMFISIS Waveform Receiver (WFR) Cross Spectral Matrix, Level 2 (L2), 6 s'), carries rightsIdentifier 'cc0-1.0'. The diagonal-components DisplayData DOI 10.48322/ht08-hj48 has an empty rightsList, so the builder should cite the NASA page plus the parent DOI.
- Natural record: One daily L2 CDF and one magnetic axis: the complete BuBu (or BvBv / BwBw) variable, about 14,395 records x 65 float32 (about 936k values, 3.7 MB). Daily files are the archive's natural granule.
- Estimated samples: 120
- Estimated primary values: 112,000,000
- Estimated download bytes: 720,000,000
- Estimated primary bytes: 450,000,000
- Decode path: Pure stdlib CDF v3 reader (the accepted cdfrange.py family) with one change. These files use data encoding 1 (NETWORK, big-endian XDR), not IBMPC, so the reader must accept encoding 1 and byte-swap the inflated GZIP payloads (struct '>f'). Probe: a copy patched to accept encoding 1 listed all zVariables and decoded one 127-record BuBu leaf to 8,255 finite values. Emit LE float32.
- Novelty kind: new_quantity
- Measurement type: plasma_wave_spectral_density
- Instrument line: Van Allen Probes EMFISIS Waveform Receiver (search-coil magnetometer)
- Archive collection: NASA SPDF CDAWeb (HDRL S3 mirror)
- Novelty evidence: There is no space-plasma wave spectral-density family at any width. plasma_wave_waveform exists only as u8 raw waveforms (Cassini RPWS, Voyager PWS). underwater_sound_spectral_density (MBARI f32) is in dB, a linear-in-log regime, unlike this linear-unit, power-law, 7-decade PSD. radio_dynamic_spectrum exists only at 8 bits. novelty.py --url matches only other SPDF missions; RBSP is present only via the REPT particle-flux f64 family (different instrument and quantity). No 'emfisis' or 'wfr' hits in the registry or ledger.
- Homogeneity: One spacecraft (RBSP-A), one receiver (WFR), one sensor class (search coil), one unit (nT^2/Hz), one product version (v1.4.3). Keep only the three magnetic diagonal components and exclude EuEu/EvEv/EwEw (different unit and sensor) and the cross terms. Spread days across 2013-2019 orbit precession; 40 days x 3 axes, for example.
- Risks: (1) The big-endian encoding needs a reader tweak. (2) Repeated quantized values near the noise floor (most common about 7.06e-11 x10 in 8k), which is mild. (3) Same broad 'wide-dynamic-range f32' look as the MMS candidate, though the structure differs (smooth 65-bin power-law spectra versus 3-D velocity space). If one is accepted first, the other could land nearer to it. (4) Whole daily files also carry the E components, so the extraction ratio is about 50%.
- Probe evidence: S3 listing: daily files about 18 MB (20150101-04). Remote parse of rbsp-a_wfr-spectral-matrix-diagonal_emfisis-l2_20150101_v1.4.3.cdf: BuBu/BvBv/BwBw/EuEu/EvEv/EwEw dtype 21 FLOAT, dims [65], max_rec 14395, GZIP. One leaf decoded: zero fraction 0.0, min 5.64e-11, median 1.30e-8, max 2.77e-4. DataCite parent DOI is cc0-1.0.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_094845_706307.jsonl`).
