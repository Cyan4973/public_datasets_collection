# Wind/WAVES Thermal Noise Receiver (TNR) Level-2 Daily Files (wi_l2_wav_tnr, NASA SPDF CDAWeb via HDRL S3): Calibrated Voltage Power Spectral Density PSD_V2, 96 Log-Spaced Channels 4-256 kHz, Native CDF_DOUBLE Float64

- Candidate id: `spdf_wind_waves_tnr_l2_psd_f64`
- Width: float64
- Quantity: Calibrated antenna voltage power spectral density (V^2/Hz) of the Wind/WAVES TNR at 96 frequency channels. The data are quasi-thermal plasma noise at the plasma line plus type III/II solar radio bursts in the solar wind at L1. Values derive from on-board log-compressed receiver levels, so each channel takes only a few hundred discrete double values per day, spanning about 1e-16 to 1e-9.
- Source: https://cdaweb.gsfc.nasa.gov/misc/NotesW.html#WI_L2_WAV_TNR
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=spdf/cdaweb/data/wind/waves/tnr_l2/, https://gov-nasa-hdrl-data1.s3.amazonaws.com/spdf/cdaweb/data/wind/waves/tnr_l2/2020/wi_l2_wav_tnr_20200418_v01.cdf
- License: CC0-1.0 (NASA Science Data license, NASA-led Wind mission). The in-file Rules_of_use is a public-release and acknowledgement request, not a restrictive notice.
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data. | In-file Rules_of_use: 'Data provided are publicly available. If used in presentations or publications, please acknowledge Wind/Waves Investigation (Karine Issautier, PI)...'
- Natural record: One UTC-day TNR L2 CDF file: the PSD_V2 zVariable, about 19,500 spectra x 96 channels in time-major order, emitted as one sample.
- Estimated samples: 32
- Estimated primary values: 60,000,000
- Estimated download bytes: 230,000,000
- Estimated primary bytes: 480,000,000
- Decode path: Pure-stdlib NASA CDF v3 reader. The repo already has working readers in the rbsp_ect_rept_l3 and spdf_mms1_fpi recipes, which can be reused. Walk CDR -> GDR -> zVDR chain to the variable PSD_V2 (data type 45 CDF_DOUBLE, dims (96,)). Follow the VXR tree to VVR/CVVR records and decompress CVVR with stdlib gzip. The encoding is IBMPC (little-endian, enc=6), so values are '<d'. Concatenate records in VXR order. MODE/ANT/ANT_A/ANT_B (int16) can be emitted as auxiliary series or used as a homogeneity gate. Verified on one 5.9 MB file with a ~60-line parser.
- Novelty kind: new_source
- Measurement type: plasma_wave_spectral_density
- Instrument line: Wind/WAVES Thermal Noise Receiver (TNR), dipole antenna voltage spectra 4-256 kHz
- Archive collection: NASA SPDF CDAWeb (HDRL S3 mirror)
- Novelty evidence: novelty.py --url .../spdf/cdaweb/data/wind/waves/tnr_l2/ --terms wind waves tnr thermal: same-path matches only to other CDAWeb missions (ICON IVM, RBSP REPT, MMS FPI, FAST ESA, ISIS-2, EMFISIS). There are no Wind or WAVES/TNR hits in local, registry, ledger or downstream. measurement_type plasma_wave_spectral_density exists only at 8 bit (Voyager PWS DN) and 32 bit (EMFISIS f32). There is no 64-bit member, and none carries this quantized-calibration double lattice.
- Homogeneity: One instrument (Wind/WAVES TNR), one variable, unit V^2/Hz, fixed 96-channel log grid (FREQUENCY constant), same calibration pipeline. The probed day has MODE=2, ANT=0, ANT_A=1, ANT_B=3 for all 19,492 records. The builder should gate each file on a single MODE/antenna configuration and skip or partition days that switch, so one regime per family. Choose a coherent day set across 1995-2026, e.g. the 1st of January each year, or fewer if bytes should be trimmed.
- Risks: (1) Mode or antenna configuration may differ in some years. Gate on MODE/ANT per file; never mix. (2) Fill or zero values may appear on data-gap days (none seen on the probed day: min 1.75e-16 > 0). verify.sh must enforce the missing-value policy. (3) Primary bytes are about 15 MB per day, so 32 days is about 480 MB, under the 1 GB cap. The builder may take fewer days if the judge prefers smaller. (4) Wind/WAVES RAD1/RAD2 L2 (same instrument suite) are probable sibling clones; do not add them in this recipe. (5) Strict v2 could pair it with other spectral families, but the per-channel cardinality (~297 values/day) and tiny-exponent lattice differ from generic noisy f64 spectra.
- Probe evidence: HDRL S3 listing is live for 1994/..2026/ (1995: 293 files, 3.1 GB; 2005: 328, 2.2 GB; 2015: 330, 2.0 GB; 2025: 333, 1.85 GB). A one-byte range GET with -L on wi_l2_wav_tnr_20200418_v01.cdf returned 206. The 5.9 MB file was fetched and parsed: PSD_V2 type 45, 19,492 x 96 = 1,871,232 values, 52,787 distinct overall, 297 distinct in channel 10 across 19,492 spectra, float32-exact 0, range 1.75e-16 to 7.87e-10. MODE is constant 2.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_64bit/scout.20261216_063115_311299.jsonl`).
