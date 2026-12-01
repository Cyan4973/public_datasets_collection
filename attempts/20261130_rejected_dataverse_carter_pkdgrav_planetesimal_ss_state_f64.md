# dataverse_carter_pkdgrav_planetesimal_ss_state_f64

- Date: 2026-11-30
- Status: rejected
- Candidate dataset: Carter & Stewart 2020 PKDGRAV planetesimal-disk ss snapshots. Each sample is one snapshot: x, y, z, vx, vy, vz of every particle, as f64.
- Source: Harvard Dataverse doi:10.7910/DVN/5YQDU9, version 1.1 (CC0 1.0). 127 ss files (initcond 25, timesnapshots 36, finaloutput 66), 628.7 MB.
- Why it looked promising: CC0 licence, a native big-endian f64 binary with a documented layout, 127 natural records, and a generating process (a collisional planetesimal disk perturbed by migrating giants) unlike the cosmological DM boxes.
- Failure class: not novel (zlsim breadth gate WEAK)
- What happened: download (628,999,301 B), build.sh, verify.sh and gate.py all passed: 127 samples, 314,359,392 B, 39.29M values, no duplicate content. `tools/autocollect/zlsim.py gate` then flagged the only primary series as redundant.
- Evidence: zlsim nearest family is local:nasa_naif_de440s_spk_coefficients_f64:spk_type2_position_chebyshev_f64, at distance 0.0497 (threshold 0.05) with loss 0.0111 (threshold 0.03). downstream:nasa_de440s_spk_coeff_f64 is also at 0.0497 / 0.0113. Own OpenZL ratio is 1.134. The next neighbours are rqcd_qcdml gauge links (0.0545) and janus solar-system i64 (0.0605). Per-stage zstd -19 ratios are 1.033 / 1.033 / 1.032, so all stages share the same byte statistics and a stage split would not help.
- Logs: .data/logs/dataverse_carter_pkdgrav_planetesimal_ss_state_f64/{build,verify}.latest.log; zlsim JSON at /tmp/autocollect/dataverse_carter_pkdgrav_planetesimal_ss_state_f64/zlsim.json
- Decision: reject. The interleaved f64 phase-space values compress the same way as the existing DE440s ephemeris coefficients. Reordering to column-major only to clear a 0.0003 margin would game the gate and depart from the source record order.
- Retry conditions: retry only if the zlsim thresholds or library change so that this series measures OK/STRONG, or if a distinct deposit field (not interleaved heliocentric state) turns out to have different compression behaviour.
