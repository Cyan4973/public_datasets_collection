# Tor Metrics CollecTor Simple Bandwidth Scanner (sbws) V3 Bandwidth Files: Per-Relay Scanner-Measured Mean Throughput bw_mean (bytes/s), UInt32

- Candidate id: `tor_sbws_relay_measured_bandwidth_u32`
- Width: uint32
- Quantity: Mean stream throughput in bytes/second that a directory authority's sbws scanner measured through each Tor relay over its recent measurement window (bw_mean key in each relay line of a bandwidth file). The 2026-10 probe saw about 10,750 relays per file, range 1,893 to 1.3e7 B/s, with nearly all values distinct.
- Source: https://collector.torproject.org/archive/relay-descriptors/bandwidths/
- Resources: https://collector.torproject.org/archive/relay-descriptors/bandwidths/bandwidths-2025-12.tar.xz, https://collector.torproject.org/archive/relay-descriptors/bandwidths/bandwidths-2026-10.tar.xz, https://collector.torproject.org/archive/relay-descriptors/bandwidths/bandwidths-2026-11.tar.xz, https://metrics.torproject.org/about.html
- License: CC0 1.0 (Tor Project waived all copyright and related rights in the data)
- License evidence: https://metrics.torproject.org/about.html
- License quote: CC0 no copyright declaration: To the extent possible under law, the Tor Project has waived all copyright and related or neighboring rights in the data.
- Natural record: One bandwidth file: a single sbws authority's published V3 bandwidth list at one hour. Emit bw_mean for all relay lines in file order. To avoid near-duplicates (bw_mean is a 5-day rolling mean), take one file per authority every 3 days over 12 monthly archives (2025-12 to 2026-11).
- Estimated samples: 540
- Estimated primary values: 5,800,000
- Estimated download bytes: 1,750,000,000
- Estimated primary bytes: 23,000,000
- Decode path: curl the monthly .tar.xz files (about 115-165 MB each). Use Python tarfile mode 'r|xz' (stdlib lzma; handles GNU ././@LongLink names) to stream members named bandwidths-YYYY-MM/DD/YYYY-MM-DD-HH-MM-SS-bandwidth-<digest>. Select by date and digest, split lines, keep lines containing 'node_id=' and 'bw_mean=', regex-extract the integer, and pack as little-endian uint32. The header timestamp and the authority digest become auxiliary metadata.
- Novelty kind: new_modality
- Measurement type: overlay_network_relay_bandwidth
- Instrument line: Tor sbws (Simple Bandwidth Scanner) at Tor directory authorities
- Archive collection: tor_metrics_collector
- Novelty evidence: No recipe, registry entry, ledger row or downstream family references torproject/collector/sbws/onionperf (grep plus novelty.py --url https://collector.torproject.org/ --terms torproject sbws onionperf all returned none). The 'tor' term hits are substring false positives. --type overlay_network_relay_bandwidth --archive tor_metrics_collector gave 0/0. Active per-node overlay-network throughput measurement is absent from the vocabulary; the closest types are network_packet_latency and traffic_counts.
- Homogeneity: Single field (bw_mean), single unit (bytes/s), single generator (sbws scanners in the 1.x era), 12 consecutive months. Leave out torflow-era files (pre-2020, no bw_mean key) and the other keys: consensus 'bw' weights (2-significant-figure rounded, about 390 distinct values, hollow) and desc_bw_* (relay self-reports copied from server descriptors, a different generation process).
- Risks: (1) The top byte of bw_mean is always zero (max about 1.3e7 < 2^24), so the values use 3 of 4 bytes, the same pattern as accepted 24-bit-in-int32 ADC families. It never stays within u16. If the screener insists on full 4-byte use, the alternative is desc_bw_obs_last (relay-observed bandwidth, up to 1.4e8, 35% above 2^24), but that is a different process. (2) Consecutive files from one authority are correlated; the 3-day stride mitigates this. (3) Relay order in a file may follow the bw sort, which gives partly sorted series; that is natural file order, not a local reordering. (4) Full xz decompression is about 21 GB of text per month, a CPU-time cost for the build only.
- Probe evidence: Archive listing has 109 monthly bandwidths-*.tar.xz files (2017-08 to 2026-11; 2026-10 is 163 MB, 2026-11 is 164 MB). A range GET of the first 3 MB of bandwidths-2026-10.tar.xz decompressed with stdlib lzma to 128.6 MB and 19 complete bandwidth files of about 7 MB each, 3-4 authorities per hour. Example: 2026-10-31-04-14-47 file has 10,756 bw_mean values, min 1987, max 12,802,487, 10,744 distinct. A sample line: 'bw=1 bw_mean=20006 bw_median=20234 consensus_bandwidth=20000 ... desc_bw_obs_last=955267 ... node_id=8AC81A91... success=1 time=2026-10-29T18:14:09'.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_093243_994082.jsonl`).
