# CESNET-TLS-Year22 PPI packet payload size uint16 development

## Outcome

Accepted `hf_cesnet_tls_year22_ppi_packet_payload_size_u16`. It holds the per-packet information (PPI) payload sizes of every TLS flow observed on the CESNET2 national research backbone over 2022, stored as native little-endian uint16. There is one sample per daily collection file.

No other family in the corpus carries packet-size sequences. The nearest accepted families are:
- `cesnet_ts24_institution_traffic_bytes_u64`: a different CESNET dataset of aggregate 10-minute byte counters.
- `cic_ids2018_cicflowmeter_flow_duration_us_i32`: one duration per flow.
- `zenodo_zeroswarm_*`: packet header fields.

Strict v2 measured STRONG. The nearest family is `tr_train:bts_crs_arr_minute` at fdist 0.18, and the production-model gap is −28.5%.

## Source and rights

- Dataset: CESNET-TLS-Year22, Zenodo 10.5281/zenodo.10608607, by Hynek, Luxemburk, Pešek, Čejka and Šiška. Paper: Luxemburk et al., Scientific Data 11 (2024), doi:10.1038/s41597-024-03927-4.
- Licence: the DataCite `rightsList` gives `cc-by-4.0` (SPDX). The HF conversion card at the pinned revision states "Source dataset © CESNET, published under CC-BY-4.0; this conversion keeps that license."
- Access path: Hugging Face `Lystea/CESNET-TLS-YEAR22-PARQUET`, revision `bc3e2a48158d481837c9a9427c2de8f747001e7a`. It holds 357 daily parquet files, 507,739,073 rows and 39.5 GB, converted from the cesnet-datazoo ORIG HDF5. Zenodo returns 403 through the proxy, so the bytes come from this third-party conversion; this is disclosed.
- Pins: each day's object size and LFS sha256 are checked against X-Linked-Size and X-Linked-ETag, and the footer length and sha256 are pinned in `days.tsv`.

## Shape and conversion

- **Quantity.** `ppi_size.list.element`: the TCP payload length in bytes, after transport headers, of each of the first ≤30 payload-carrying packets of a flow, in both directions and in packet order. Upstream leaves out zero-payload packets.
- **Download.** `download.sh` range-GETs only the trailer, the footer, and the `ppi_size` and `ppi_len` column chunks of each row group. Every response must be a 206 of exactly the requested length, with a matching Content-Range.
- **Decoder.** It is pure stdlib: Thrift compact footer and page headers, ZSTD via `compression.zstd`, PLAIN dictionaries, RLE_DICTIONARY/PLAIN pages, and v1/v2 levels. It keeps only leaves with def==3 and maps them through the INT32 dictionary.
- **Fatal checks.** Each of these aborts the run:
  - `ppi_len` has nulls or falls outside 1..30.
  - Any definition level is not 3.
  - The number of list starts differs from num_rows.
  - Any list length differs from that row's `ppi_len`.
  - The leaf count differs from sum(`ppi_len`).
  - Any value falls outside 1..1460.
- **Output.** Values are written unchanged as `<H`.
- **Record unit.** One sample is one daily flow table, the upstream release unit, following the capture-day flow table precedent of `cic_ids2018_cicflowmeter_flow_duration_us_i32`. Flows run in file order and packets in PPI order.
- **Day selection.** The recipe takes every 18th of the 357 sorted day files, starting at D20220110. D20221115 and D20221219 are excluded because their footer statistics show values up to 1480; a selected excluded file is replaced by the next file, so only D20221115 became D20221116. Values are never clipped.

## Accepted output

| | |
|---|---|
| Samples | 20 (D20220110 … D20221223) |
| Flows | 26,634,953 |
| Primary values | 373,282,059 |
| Primary bytes | 746,564,118 |
| Min / median / max sample | 7,566,025 / 20,418,192.5 / 38,548,246 values |
| Flows per day | 503,101 – 2,611,362 |
| Value range | 1 – 1460, all 1,460 distinct values in every sample |
| Share above 255 | 54.8 – 62.0% |
| Mode share | 3.7 – 8.2% (1460 or 31) |
| Projected download | 481,786,479 B (out of 2,068,572,761 B of whole objects) |

## Judge checks

- **Gate.** `gate.py` passed with no warnings.
- **Verify.** I ran `verify.sh` myself and it exited 0. It re-decoded all 20 days and matched each byte for byte against the sample and the download-time sha256. It also recomputed the index fields and passed the degeneracy floors and manifest totals.
- **Offline scripts.** `build.sh` and `verify.sh` use only local files.
- **Download bytes.** The download log reports fetched_bytes=481,786,479, which equals the manifest and the sum of the `days.tsv` pins.
- **Bytes.** I read all 20 samples with struct and array:
  - Entropy is 7.99 to 8.40 bits and the zlib-6 ratio is 2.30 to 2.60.
  - Only high bytes 0 to 5 occur, so the u16 width is honest.
  - There is no zero padding and no fill.
- **Flow alignment.** I decoded `ppi_len` for D20220110 and D20221223:
  - sum(`ppi_len`) equals the value count.
  - The first packet of each flow is 517 B (ClientHello) for 45% and 34% of flows, with more than 1000 B in under 0.1%.
  - Second packets are dominated by MSS-capped 1460/1380/1418/1448.
  - `ppi_len` runs 3..30, with about 16% of flows at the 30-packet cap.
- **Excluded day.** I probed the footer of D20221115 with small range GETs. It shows `ppi_size` max 1480 in row groups 0 and 1, which confirms the disclosed reason for the exclusion.
- **Rights.** I fetched the DataCite record (cc-by-4.0) and the HF card at the pinned revision (cc-by-4.0, licence carried over) myself. The DataCite description confirms that the sizes are TCP payload after headers, zero-payload packets are omitted, and sequences hold at most 30 packets.
- **Novelty.**
  - `novelty.py --terms` matches only the unrelated CESNET-TimeSeries24 u64 family. `--type/--instrument/--archive` returns 0/0/0.
  - `novelty.py --url` crashed on an unrelated bracketed URL in another recipe, so I grepped for the Lystea, CESNET-TLS and 10608607 hosts and paths instead; only this candidate matched.
  - The downstream 16-bit list has no packet-size family.
  - Labelled `new_quantity`: the network-traffic modality already exists in the corpus.
- **Credentials and personal data.** No credentials appear in any script. IP, SNI and JA3 columns are never downloaded.
- **Caveats.**
  - The bytes come from a third-party HF conversion; it is CC BY 4.0, its row count matches the paper, and the values have the expected TLS fingerprint.
  - The primary output is 746.6 MB, under the 1 GB cap.
