# nasa_pds_magellan_arcdr_adf_altimeter_echo_profile_u8

- Date: 2026-12-21
- Status: rejected
- Candidate dataset: Magellan ARCDR Altimetry Data File (ADF) non-range-sharpened echo profiles (ar_prof[302], UnsignedByte), uint8, one sample per orbit file
- Source: https://pds-geosciences.wustl.edu/mgn/urn-nasa-pds-magellan_arcdr/data/ (PDS4 bundle urn:nasa:pds:magellan_arcdr, PDS Geosciences Node), license NASA SMD open-data policy
- Why it looked promising: native 8-bit archive quantization of planetary radar-altimeter echo profiles with a strict 302-bin record period, public anonymous access, and clean fixed-record binaries with PDS4 labels
- Failure class: not novel (Strict v2 quantitative clone)
- What happened: download (474,550,263 bytes, 400 highest-version orbit ADFs plus labels), build, verify and gate.py all passed: 400 samples, 134,572,106 bytes, 256 distinct codes, top share 0.040, 0.69% of footprints AR_CBAD-flagged (kept and reported). The advisory `tools/autocollect/strict_v2.py gate` then returned verdict WEAK, redundant=true: the only primary series is a clone of tr_ood:srs_band_b_75_180mhz_u8 and of local noaa_rstn_sagamore_hill_srs_spectra_u8 band B.
- Evidence: Strict v2 vs tr_ood:srs_band_b_75_180mhz_u8 gave fdist 0.1144 (<0.15), d_bf 0.0203 (<0.05), c_top3 0.0204 (<0.10), gap -1.1% vs 0.0% (compatible). Vs local RSTN SRS band B it gave fdist 0.115, d_bf 0.0037, c_top3 0.010. The next non-clone neighbour is em122 beam quality factor (fdist 0.178, d_bf 0.050). best_bf is 1.698 for the candidate vs 1.664 / 1.692 for SRS band B.
- Logs: .data/logs/nasa_pds_magellan_arcdr_adf_altimeter_echo_profile_u8/{build,verify}.latest.log; .data/pipeline/logs/nasa_pds_magellan_arcdr_adf_altimeter_echo_profile_u8/download.20261221_031530.log; /tmp/autocollect/nasa_pds_magellan_arcdr_adf_altimeter_echo_profile_u8/sv2.json
- Decision: reject. No legitimate repair stays within this 8-bit candidate. Reordering, transposing and per-footprint rescaling are excluded; ar_rsprof is a sibling made of the same speckled echoes; templates are model output, not measurements.
- Retry conditions: reconsider only as a different candidate, e.g. physical float32 radar cross-section (code x ar_scale, with VAX-float handling per the SIS), or other ARCDR fields (e.g. ADF fitted surface parameters or RDF radiometry) checked against Strict v2 before authoring, or if the RSTN SRS band B families are removed from the reference pool.
