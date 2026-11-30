# FCC Measuring Broadband America (SamKnows Whitebox) Raw 2023 Web-Browsing Test: Per-Fetch Download Throughput bytes_sec per Whitebox-Month, UInt32

- Candidate id: `fcc_mba_samknows_webget_throughput_u32`
- Width: uint32
- Quantity: Average application-level download throughput in bytes/second when a SamKnows whitebox fetches a popular web page and all its resources (curr_webget.csv column bytes_sec). Measured on US residential fixed-broadband lines (DSL, cable, fiber, satellite). Values run from about 1e4 to 1.25e8 B/s and cluster by ISP service tier; lines above 134 Mbps use the top byte.
- Source: https://data.fcc.gov/download/measuring-broadband-america/2023/
- Resources: https://data.fcc.gov/download/measuring-broadband-america/2023/data-raw-2023-jan.tar.gz, https://data.fcc.gov/download/measuring-broadband-america/2023/data-raw-2023-feb.tar.gz, https://data.fcc.gov/download/measuring-broadband-america/2023/data-dictionary-sept2022.xlsx
- License: US Government work (FCC open data program); published for public use without any restrictions (public domain)
- License evidence: https://docs.fcc.gov/public/attachments/FCC-24-136A6.txt
- License quote: As part of an open data program, all methodologies used in the program are fully documented, and all collected data is published for public use without any restrictions.
- Natural record: One whitebox unit's month of web-browsing test results: all curr_webget.csv rows for one unit_id in the 2023-01 raw release, in dtime order. The test runs hourly against nine websites, about 6,500 fetches per unit-month. Emit successful fetches only (successes=1, failures=0); the time and URL index can be auxiliary.
- Estimated samples: 2,500
- Estimated primary values: 16,000,000
- Estimated download bytes: 2,000,000,000
- Estimated primary bytes: 64,000,000
- Decode path: curl -L -A 'Mozilla/5.0' (www.fcc.gov is behind Akamai and returns 403, but data.fcc.gov/download serves plainly). Then stream the tar with Python tarfile mode 'r|gz' and extract only member 2023MM/curr_webget.csv. Parse with csv.DictReader (header: unit_id,dtime,target,address,fetch_time,bytes_total,bytes_sec,objects,threads,requests,connections,reused_connections,lookups,request_total_time,...,successes,failures; check the exact header first), group by unit_id, cast bytes_sec to int, and pack as little-endian uint32 with struct/array('I').
- Novelty kind: new_modality
- Measurement type: broadband_access_throughput
- Instrument line: SamKnows Whitebox (FCC MBA panel, fixed residential broadband)
- Archive collection: fcc_measuring_broadband_america
- Novelty evidence: novelty.py --url https://data.fcc.gov/download/measuring-broadband-america/ found no URL matches in recipes, registry, ledger or downstream. The term hits ('fcc', 'broadband') are false positives: crystal 'fcc' phase and broadband seismometers. --type broadband_access_throughput --archive fcc_measuring_broadband_america gave 0/0. The vocabulary has network_packet_latency (Starlink irtt RTT i32), traffic_counts (CESNET aggregate bytes u64) and vm_telemetry, but no end-user access-line throughput measurement.
- Homogeneity: One test (SamKnows webget), one unit (bytes/s), one generation process (whitebox client fetch of a page and its resources), one month and one release (2023 raw). Tier differences between units are the natural population of the same quantity, not a regime mix: same unit and integer lattice. Keep httpgetmt, udplatency and the other test files out of this family.
- Risks: (1) The member list beyond the first two entries (curr_httpget.csv, curr_udpcloss.csv) could not be seen without the full 2 GB download. curr_webget.csv is documented in the data dictionary, but its row count per unit is estimated from the documented hourly schedule. If the per-unit-month median is under 1000, the builder should use a unit-quarter by also taking the feb tarball (still under the 5 GB cap), or switch to curr_httpgetmt bytes_sec. (2) Confirm bytes_sec is printed as an integer; if it has decimals it would need f32/f64 instead. (3) Download/primary ratio is about 30:1; tolerable given about 64 MB of kept signal. (4) Plan-tier clustering could make values repetitive, but it is still a genuine heavy-tailed u32 magnitude.
- Probe evidence: Directory listing of https://data.fcc.gov/download/measuring-broadband-america/2023/ shows data-raw-2023-{jan..jul}.tar.gz (1.6-2.0 GB each, HTTP 200). A range GET of 0-8000000 on data-raw-2023-jan.tar.gz returned a valid gzip+tar stream: member 202301/curr_udpcloss.csv with header unit_id,dtime,duration,target,address,packets and integer microsecond durations. The data-dictionary-sept2022.xlsx (14 KB) lists curr_webget.csv with fetch_time (µs), bytes_total, and bytes_sec described as 'Average speed of downloading HTML content and then concurrently downloading all resources (Units: bytes/sec)'. FCC-24-136A6 Technical Appendix: 'The web browsing test, performed once every hour, measures the total time it takes to request and receive webpages ... from nine popular websites.'

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_093243_994082.jsonl`).
