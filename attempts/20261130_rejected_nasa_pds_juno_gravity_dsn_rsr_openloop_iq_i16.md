# nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Juno gravity science DSN Radio Science Receiver (RSR) open-loop X-band 1-ksps complex baseband I/Q, native int16
- Source: PDS Atmospheres Node, https://atmos.nmsu.edu/PDS/data/jnogrv_0001/DATA/RSR/ and https://atmos.nmsu.edu/PDS/data/jnogrv_1001/DATA/RSR/ (CC0 under the NASA Science Data license)
- Why it looked promising: No RSR or open-loop receiver family exists locally or downstream. The data is native 16-bit ADC I/Q with a fully documented format (JPL D-16765) and MD5-checked PDS3 labels.
- Failure class: not novel (compression-behaviour redundancy)
- What happened:
  - The 15 selected products (X-downlink, nominal 2-way XnnXnn, 1 ksps, at most 70 MB each) downloaded: 806,802,860 bytes in 1125 s.
  - build.sh, verify.sh and gate.py all passed: 15 samples, 378,470,000 values, 756,940,000 bytes, 0 data-error rows, 0 time gaps. Saturated values are at most 3.7e-6 of any sample.
  - The zlsim breadth gate returned WEAK / redundant.
- Evidence: `python3 tools/autocollect/zlsim.py gate staging/nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16` gave exit 3.
  - Own held-out ratio 1.1157.
  - Match: hyg_star_absolute_mag_mmag_i16 (local and downstream), distance 0.0438, loss -0.0006.
  - Neighbours: grabmyo_semg_trial_i16 (distance 0.0368, loss 0.0352); chopin_solo_piano_pcm_s16_stereo (distance 0.0457, loss 0.0544).
  - At 1 ksps the residual-Doppler phasor plus receiver noise is near-incompressible, and indistinguishable at byte level from existing high-entropy int16 families.
- Logs: .data/pipeline/logs/nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16/download.20261130_102923.log; .data/logs/nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16/{build,verify}.latest.log; /tmp/autocollect/nasa_pds_juno_gravity_dsn_rsr_openloop_iq_i16/zlsim.json
- Decision: Rejected as redundant by the calibrated zlsim rule. Changing the representation would not change the content's compressibility.
- Retry conditions: Retry if the zlsim library or thresholds change so that near-incompressible i16 families are no longer matched, or if a distinct RSR product type gives a non-redundant zlsim result. Examples: higher-rate (16/100 ksps) products or 8-bit resolution products with different structure.
