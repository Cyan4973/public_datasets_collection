# CESNET-QUICEXT-25 PPI inter-packet time uint16 development

## Outcome

`hf_cesnet_quicext25_ppi_inter_packet_time_ms_u16` is accepted. It holds the per-packet information (PPI) inter-packet times of every QUIC flow observed on the CESNET3 national research backbone between June 2024 and May 2025, stored as native little-endian uint16 milliseconds. There is one sample per daily collection file.

No other family in the corpus carries packet inter-arrival timing. The nearest accepted network families are:
- `hf_cesnet_tls_year22_ppi_packet_payload_size_u16`: the same exporter, but a different dataset (CESNET2, 2022, TLS) and a different quantity (payload size).
- `cesnet_ts24_institution_traffic_bytes_u64`: aggregate byte counters.
- `cic_ids2018_cicflowmeter_flow_duration_us_i32`: one duration per flow.
- `zenodo_starlink_irtt_rtt_i32`: probe RTTs.

Strict v2 measured STRONG:
- The nearest family is `local:nasa_pds_lro_crater_pha_events_u16` at fdist 0.698.
- The best depth-3 ratio is 4.53, from `zl.sparse_num`.
- The production-model gap is -2.65%.
- There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- **Dataset.** CESNET-QUICEXT-25, Zenodo 10.5281/zenodo.17249078, by Luxemburk, Hynek and Mücke (CESNET, 2025). Paper: Mücke et al., *Waiting for QUIC*, Proc. ACM Netw. 3 (CoNEXT4), doi:10.1145/3768988.
- **Licence.** The DataCite `rightsList` gives `cc-by-4.0` (SPDX). The DataCite field list explicitly includes `PPI: [[inter-packet times], [packet directions], [packet sizes]]`, so the emitted quantity is part of the licensed release. The HF conversion card at the pinned revision has `license: cc-by-4.0` and says: "Source dataset © CESNET, published under CC-BY-4.0; this conversion keeps that license."
- **Access path.** Hugging Face `Lystea/CESNET-QUICEXT25-PARQUET`, revision `4180d7d97e440e7fdf9e43693e052509074999a4`: 360 daily parquet files, 194,296,462 rows, 17.07 GB, converted from the cesnet-datazoo ORIG HDF5. Zenodo returns 403 through the proxy, so the bytes come from this third-party conversion, as with the accepted TLS-Year22 sibling. This is disclosed in the manifest.
- **Pins.** For each day, the object size and LFS sha256 are checked against X-Linked-Size and X-Linked-ETag. The footer length, footer sha256, row count, row-group count, leaf count and chunk bytes are pinned in `days.tsv`.

## Shape and conversion

- **Quantity.** `ppi_ipt.list.element` is the time in integer ms since the previous packet of the same flow. It covers the first 30 packets or fewer, in both directions and in packet order. The first packet of every flow is 0 (0 of 10,636,964 flows have a non-zero first value); that structural zero is native and kept.
- **Download.** `download.sh` range-GETs only the 8-byte trailer, the footer, and the `ppi_ipt` and `ppi_len` column chunks of each row group. Every response must be a 206 of exactly the requested length, with a matching Content-Range total. A full semantic decode runs at download time.
- **Decoder.** `cesnet_pq.py` from the accepted TLS-Year22 recipe, extended only with FLOAT leaves. Values come back as raw binary32 bit patterns, so -0.0, NaN and non-integers stay visible. The decoder is pure stdlib: Thrift compact footer and page headers, ZSTD via `compression.zstd`, PLAIN dictionary, RLE_DICTIONARY/PLAIN pages, and v1/v2 levels (max_rep 1, max_def 3).
- **Fatal checks.** Each of these rejects the day:
  - `ppi_len` has nulls or falls outside 1..30.
  - Any definition level is not 3.
  - The number of list starts differs from num_rows.
  - Any list length differs from `ppi_len`.
  - The leaf count differs from sum(`ppi_len`).
  - Any float is not ±0.0 and not a finite positive exact integer ≤ 65535.

  Nothing is rounded, clipped or dropped. Realized: no stored -0.0, no non-integers, no excluded days.
- **Record unit.** One sample is one daily flow log, the upstream release unit, following the TLS-Year22 and CIC capture-day flow-table precedent. Flows run in file order and packets in PPI order, with no regrouping by label.
- **Day selection.** A fixed rule takes the 1st and the 15th of every month, 24 days. None of the upstream gaps (2024-10-31, 2024-12-11..14) falls on a selected date, so nothing is substituted.

## Accepted output

| | |
|---|---|
| Samples | 24 (D20240601 … D20250515) |
| Flows | 10,636,964 (14,750 – 1,023,533 per day) |
| Primary values | 253,886,860 |
| Primary bytes | 507,773,720 |
| Min / median / max sample | 360,329 / 8,301,754.5 / 24,356,875 values |
| Value range | 0 – 64,999 ms (per-day max 64,982 – 64,999) |
| Zero share | 48.4 – 52.4% per day (49.9% overall) |
| Share above 255 | 1.43 – 3.24% per day (1.91% overall) |
| Distinct values | 4,437 – 32,382 per day, 57,106 overall |
| Projected download | 196,026,092 B (out of 938,423,456 B of whole objects) |
| zlib-9 / xz (4 MB prefix) | 3.30 – 3.58 / 4.00 – 4.49 |

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it exited 0. It re-decoded all 24 days and matched each byte for byte against the sample and the download-time sha256. It checked float32 == uint16 element by element through `array('f')`, recomputed the index fields, and passed the degeneracy floors and manifest totals.
- **Offline scripts.** `build.sh` and `verify.sh` use only local files; a grep finds no network code in the Python scripts. The download log reports fetched_bytes=196,026,092, which equals the manifest and the `days.tsv` pins.
- **Decoder diff.** I diffed `cesnet_pq.py` against the accepted TLS-Year22 copy. The only change is the FLOAT leaf, through the same 4-byte PLAIN/dictionary path with type code `'I'`.
- **Footer statistics.** These are independent of page decoding. For D20250315 (1 row group) and D20241015 (3 row groups), footer `num_values` equals sum(`ppi_len`), and footer stat min/max (-0.0, 64,993 / 64,997 / 64,993 / 63,138) equals the min/max of the decoded sample segment.
- **Bytes.** I read samples with `array('H')`:
  - There is a smooth geometric body: 0 at about 50%, 1 ms at 12-15%, p90 19-26 ms.
  - The heavy tail reaches 65 s, with no pile-up at a cap.
  - D20241115 uses 254 distinct high bytes, and 1.04% of values are at or above 1024 ms. The u16 width is honest: an 8-bit version would have to clip.
  - All sample sha256 values are unique and there are no shared prefixes.
- **Flow structure.** Per-position statistics on two days are physically coherent:
  - Position 0 is always 0.
  - Position 1 carries the handshake RTT (median 1-3 ms, p90 25-29 ms).
  - Position 3 is 61-89% zero (coalesced handshake packets).
  - Positions 20-29 carry keep-alive and idle spikes near 5 s and 25 s.
  - The zero share does not rise toward the end of a flow, so no padding leaked through the conversion's PPI_LEN trim.
- **Rights.** I fetched the DataCite record (cc-by-4.0, with PPI inter-packet times listed among the fields) and the HF card at the pinned revision (cc-by-4.0, licence carried over) myself.
- **Novelty.**
  - `novelty.py --terms` matches only the CESNET TS24 and TLS-Year22 recipes, which are different source datasets and quantities. `--type` and `--instrument` return 0.
  - `--url` crashes on an unrelated bracketed URL in another recipe, so I grepped the manifests instead: Lystea appears only for the TLS-YEAR22 repo, and QUICEXT appears nowhere else.
  - The downstream `le-u16` corpus has no network-timing family. Its nearest kind, `midi_event_delta_ticks_u16`, was covered by Strict v2.
- **Credentials and personal data.** No credentials appear in any script. Only IPT values are emitted; IP, SNI, port and label columns are never downloaded.
- **Caveats.**
  - The bytes come from a third-party HF conversion. Its row total matches the HF card.
  - The HF card says the raw Zenodo parquet lacks PPI, which conflicts with the DataCite field list. Either way, PPI is part of the CC BY 4.0 release.
  - DataCite also notes reduced data volume on 2024-12-15 and a smaller outage on 2025-03-15..16. The README does not mention these. D20241215 (215,229 flows) and D20250315 (45,094 flows) are natural low-volume days with the same distribution as the rest.
  - Width honesty rests on a genuine heavy tail (about 2% above 255) rather than a body above 255. That is about 50 times the screened-out DMSP case, and the full 16-bit range is used.
