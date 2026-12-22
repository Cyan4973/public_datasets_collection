# CESNET-TimeSeries24 (CESNET backbone, 40 weeks, Koumar et al. Sci Data 2025; HF Lystea/CESNET-TIMESERIES24-RAW verbatim Zenodo 13382427 mirror, CC BY 4.0) IP-Address Sample: Per-Host Hourly TCP Packet Share (tcp_udp_ratio_packets) and Outgoing Packet Share (dir_ratio_packets), published at 0.01 resolution and stored as exact integer hundredths 0-100, Hour Order, One IP-Address Series (>=1000 hourly windows) per Sample, 1,000-Host Sample Archive, UInt8

- Candidate id: `cesnet_ts24_ip_hourly_tcp_udp_dir_packet_ratio_pct_u8`
- Width: uint8
- Quantity: Per-host hourly share of a host's packets carried over TCP (vs UDP), and the share sent outgoing. Both are published as 2-decimal fractions, so integer hundredths are an exact re-expression of the lattice.
- Source: https://huggingface.co/datasets/Lystea/CESNET-TIMESERIES24-RAW
- Resources: https://huggingface.co/datasets/Lystea/CESNET-TIMESERIES24-RAW/resolve/main/ip_addresses_sample.tar.gz, https://huggingface.co/datasets/Lystea/CESNET-TIMESERIES24-RAW/raw/main/README.md, https://huggingface.co/datasets/Lystea/CESNET-TIMESERIES24-RAW/resolve/main/ts24-manifest.json, https://doi.org/10.1038/s41597-025-04603-x
- License: CC BY 4.0
- License evidence: https://huggingface.co/datasets/Lystea/CESNET-TIMESERIES24-RAW/raw/main/README.md
- License quote: license: cc-by-4.0 ... 'Source dataset © CESNET, **CC-BY-4.0**; mirrored under the same license.' 'These are the upstream tar.gz archives, byte-identical, not a conversion.'
- Natural record: One monitored IP address's complete hourly series (agg_1_hour/<id_ip>.csv, up to ~6,717 windows over 40 weeks; windows with no traffic are absent), in id_time order. Keep hosts with >=1000 rows.
- Estimated samples: 850
- Estimated primary values: 8,000,000
- Estimated download bytes: 170,864,480
- Estimated primary bytes: 8,000,000
- Decode path: curl the single 170,864,480 B ip_addresses_sample.tar.gz (resume plus speed-limit). Use stdlib tarfile/gzip and read only ip_addresses_sample/agg_1_hour/*.csv. Verified header: id_time,n_flows,n_packets,n_bytes,sum_n_dest_asn,average_n_dest_asn,std_n_dest_asn,sum_n_dest_ports,average_n_dest_ports,std_n_dest_ports,sum_n_dest_ip,average_n_dest_ip,std_n_dest_ip,tcp_udp_ratio_packets,tcp_udp_ratio_bytes,dir_ratio_packets,dir_ratio_bytes,avg_duration,avg_ttl. For each of the two columns, check <=2 decimals and [0,1], take code=round(v*100) with an exactness assert, and emit u8 in id_time order. Two primary series; skip the *_bytes siblings.
- Novelty kind: new_quantity
- Measurement type: network_traffic_protocol_mix_ratio
- Instrument line: CESNET2 backbone IPFIX flow monitoring probes (per-IP 10-min aggregates re-aggregated hourly)
- Archive collection: huggingface_lystea_cesnet_mirror
- Novelty evidence: novelty.py --terms timeseries24 hits only cesnet_ts24_institution_traffic_bytes_u64 (64-bit n_bytes from a different archive, institutions.tar.gz) and the downstream institution_n_bytes_u64. The ip_addresses_sample archive and the ratio quantities are unused. CESNET TLS/QUIC u16 recipes are different datasets. The vocabulary has traffic_counts and network_flow_duration but no protocol-mix or direction-ratio type at any width.
- Homogeneity: Same unit (packet fraction, 0.01 lattice), same hourly window, same CESNET flow pipeline, same 40 weeks, one host per sample. Host roles produce the natural regime spread: pure-TCP servers pinned at 98-100, mixed hosts at 20-40. The two series are distinct processes (protocol share vs direction balance).
- Risks: (1) Same upstream dataset as an accepted u64 recipe (different archive and quantity); a strict judge may still call it the same source. (2) dir_ratio_packets is a bell around 40-50 and may be a Strict v2 clone or sibling-flagged; drop it if so and keep tcp_udp_ratio_packets. (3) The series are aggregates, though each sample is a full 40-week host series. (4) Only the hourly files were verified; the 10-minute files sit later in the tar and were not inspected, so do not switch to them without checking the schema. Some hosts show an even-hundredth preference (an upstream artifact; keep it).
- Probe evidence: HF tree API: ip_addresses_sample.tar.gz 170,864,480 B. Range GETs of 2, 8 and 20 MB succeeded and stream-decompressed. Members: agg_10_minutes/, agg_1_hour/, agg_1_day/, identifiers.csv (1,000 hosts), agg_1_hour/100610.csv (6,694 rows). Stats: 100610 tcp_udp has 2 decimals max and 89 distinct values, top 98/96/97; 10158 tcp_udp is 100 in 2,905 of 4,715 rows; 10125 tcp_udp centers on 26-32; dir_ratio has 60-89 distinct values centered on 40-50; host 101925 has 541 rows (filtered).

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_8bit/scout.20261221_191022_256604.jsonl`).
