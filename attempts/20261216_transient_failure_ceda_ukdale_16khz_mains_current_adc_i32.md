# ceda_ukdale_16khz_mains_current_adc_i32

- Date: 2026-12-16
- Status: transient_failure
- Candidate dataset: UK-DALE 16 kHz whole-house mains current: raw 24-bit ADC codes, sign-extended to int32 LE. One complete hour each for house_1 2013/2014/2015 and house_2 2013.
- Source: UKERC Energy Data Centre archive at CEDA, dataset 887733b3-4c04-471f-9404-9f7459c4a1a0 (DOI 10.5286/ukerc.edc.000002), https://dap.ceda.ac.uk/edc/d1/887733b3-4c04-471f-9404-9f7459c4a1a0/data/version_0/
- Why it looked promising: genuine 24-bit-in-int32 electrical waveform ADC codes; licence is CC BY 4.0 (confirmed again on the EDC page during this run); 4 hour files are pinned by size, CEDA md5 and STREAMINFO; the recipe is fully written and self-tested on synthetic FLACs.
- Failure class: source unreachable (transient outage at CEDA)
- What happened: download.sh passed its selftest and the EDC licence check, then the first fetch from dap.ceda.ac.uk (calibration_house_1.cfg) failed with HTTP 503 on every retry. The 503 is the outbound proxy reporting a TCP connect timeout to CEDA, not an answer from CEDA. No FLAC bytes were fetched; 43,766 B of metadata are present.
- Evidence: proxy Proxy-Status reads "connection_timeout ... Failed to connect to server" for both 130.246.1.20 and 2001:630:3b:40::82f6:114. dap.ceda.ac.uk, data.ceda.ac.uk and catalogue.ceda.ac.uk all time out; www.ceda.ac.uk and ukerc.rl.ac.uk return 200. The CEDA news page lists no maintenance for 2026-12-16. During the author phase, a one-byte range GET to dap.ceda.ac.uk returned 206.
- Logs: .data/pipeline/logs/ceda_ukdale_16khz_mains_current_adc_i32/download.20261216_173459.log
- Decision: stop for now and keep the staging recipe unchanged, except for a new fail-fast reachability check in download.sh (exit 75 when CEDA is down).
- Retry conditions: a one-byte range GET with -L to https://dap.ceda.ac.uk/edc/d1/887733b3-4c04-471f-9404-9f7459c4a1a0/data/version_0/calibration_house_1.cfg returns 206/200. Then re-run download.sh as is (803,474,665 B FLAC + less than 100 KB metadata), then build, verify and gate.
