# cyverse_ucrb_parflow_clm_subsurface_saturation_f64

- Date: 2026-12-23
- Status: transient_failure
- Candidate dataset: ParFlow-CLM Upper Colorado River Basin simulation (Tran et al., Sep 2020). Subsurface saturation `satur` PFB files, one per water year, WY1983–2019 (37 files, 608x896x5, f64 big-endian, inactive cells = -FLT_MAX), emitted as active-cell LE f64 samples.
- Source: CyVerse Data Commons, DOI 10.25739/nv2q-ct31, files at https://data.cyverse.org/dav-anon/iplant/projects/commons_repo/curated/Tran_UpperCO_simulation_Sep2020/<WY>/satur/UC_clm_<WY>.out.satur.04380.pfb. License CC0-1.0 per the DataCite rightsList.
- Why it looked promising: genuine 3-D hydrologic model state, natively f64, bounded in [0,1] with a fixed active mask. Clean annual records of about 1.5 M values each, about 440 MB realized. The license is clear.
- Failure class: transient_failure (source host IP block / anti-crawler captcha)
- What happened: in the author phase, 37 quick HEAD requests set off CyVerse's anti-crawler. About 11 succeeded, then every davrods request was redirected with 307 to https://unblockme.cyverse.org/ (a captcha). The driver's download run (20:25–23:29 PST) fetched the DataCite record (a different host, which works) and then hit the block 13 times, waiting 15 min each time. It exited 75. A probe at 23:30 PST still got the 307. The alternative de.cyverse.org/anon-files path returns 404. Anonymous automated access is impossible until the block lifts or a person solves the captcha from this IP.
- Evidence: download log tail shows "BLOCKED by CyVerse anti-crawler (307 https://unblockme.cyverse.org/) on readme.txt" blocks #1–#13, then FATAL. A manual `curl -r 0-0` on readme.txt at 23:30 PST returned `307 https://unblockme.cyverse.org/`.
- Logs: .data/pipeline/logs/cyverse_ucrb_parflow_clm_subsurface_saturation_f64/download.20261223_202545.log
- Decision: keep the complete recipe in staging (download/build/verify scripts, parsers self-tested on synthetic PFB files). Do not retry until the IP block has cleared.
- Retry conditions: a single `curl -sS -o /dev/null -r 0-0 -w '%{http_code}' https://data.cyverse.org/dav-anon/iplant/projects/commons_repo/curated/Tran_UpperCO_simulation_Sep2020/readme.txt` returns 200/206 instead of 307 to unblockme.cyverse.org (after a cooldown of at least 24–48 h, or after a person clears the captcha for this egress IP). Then re-run the existing download.sh unchanged; it throttles to one request every 15 s.
