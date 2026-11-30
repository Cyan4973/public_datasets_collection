# Netherlands NOKIA commercial-microwave-link received level int8 development

## Outcome

Accepted `tudelft_4tu_nl_cml_nokia_received_power_i8` with one primary series, `cml_nokia_rsl_minmax_i8`.

This is the first commercial-microwave-link (CML) received-signal-level family in the corpus, local or downstream. The one existing `rf_signal_strength` family is `zenodo_lora24_indoor_rssi_i8`. It holds indoor 2.4 GHz LoRa RSSI recorded per packet. This recipe instead holds 15-minute minimum and maximum received levels of fixed outdoor terrestrial backhaul links, mostly 38 GHz, whose stable baselines dip when rain attenuates the path. Novelty kind: `new_source`. zlsim breadth verdict: OK. The nearest family is `fastq_phred_u8` at distance 0.090, and every neighbour loses at least 21% when compressing this data.

## Source and rights

- Source: *Four-year commercial microwave link dataset for the Netherlands*, by Overeem, Walraven, Leijnse and Uijlenhoet, 4TU.ResearchData, 2024. doi:10.4121/be252844-b672-471e-8d69-27269a862ec1.v1. Data provider: T-Mobile NL, now Odido.
- Archive: `RawCMLdata.zip`, the original operator export. Size 12,570,246,522 B, MD5 `66f99c11ab3571137a5448c6abe1ad2a`, UUID `ef14e92c-5847-4958-b535-215c21ca72b8`.
- Fetched: the 333 `RawCMLdata/2014/NOKIA_FH_<M>-<D>-2014.csv.gz` members, one HTTP range request each (951,749,552 range bytes). Each is checked against the zip64 central directory, which is itself pinned by sha256 `975346a0…9f28e69` (338,812 B), and verified by CRC-32 and the exact CSV header. No NEC bytes are fetched.
- License: CC BY 4.0. The 4TU v2 item metadata declares `{"name":"CC BY 4.0","url":"https://creativecommons.org/licenses/by/4.0/"}` for the item that lists `RawCMLdata.zip`. `download.sh` re-checks the license, DOI, UUID, size and MD5 on every run.
- Access: anonymous, no credentials. The rows describe infrastructure (site IDs and endpoint coordinates, kept in the index only) and radio levels, not subscribers.

## Shape and conversion

- Natural record: one NOKIA sub-link over calendar year 2014. A sub-link is the exact tuple of all nine static descriptor columns. LINK_ID plus SITE_ID is not unique, because protected or parallel radios share it.
- Primary values: `RF_INPUT_LEVEL_MIN` and `RF_INPUT_LEVEL_MAX`, decimal integers in dBm, written unchanged as int8 and interleaved as `[Pmin, Pmax]` per 15-minute record in ascending source timestamp order. The sample is rank 2, `[record_15min, level_min_max]`.
- Row selection: 15 fields, `PERIOD_DURATION == 15`, seconds `00` (the authors' `RawCML_to_RAINLINKFormat.R` selection), and integer levels in int8 range. This dropped 0 of 36,177,327 rows.
- Gaps are not filled. A repeated timestamp keeps the first row; no retained sample has any.
- Sub-link exclusions:
  - 88 keys with fewer than 1,000 records (20,840 rows);
  - 1 ambiguous key with two radios under identical descriptors (57,449 rows);
  - 0 constant series.
- Sentinel-like levels are kept as the source has them: -1 dBm only as (-1,-1) records, and outage floors near -100 dBm.

## Accepted output

- Members: 333; 32 calendar days of 2014 have no NOKIA member and are listed in the README.
- Distinct sub-link keys: 1,720. Retained samples: **1,631**.
- Primary values: **72,198,076** int8, the same number of bytes.
- Sample values: min 2,480, median 53,574, max 63,856. Records per sample: min 1,240, median 26,787, max 31,928.
- Window: local 2014-01-01 00:00 to 2014-12-31 23:45; 31,964 distinct timestamps.
- Value range: -127 to +6 dBm, mode at -51 dBm.
- Bands per sample (GHz): 37-39: 1,211; 25-26: 306; 18-19: 50; 57-58: 32; other: 32.
- Aggregate decoded SHA-256, over the samples concatenated in index order: `661b0dfa543abb0de97f7e79761249c3d14927260dcd5c0986dbf80f7d24b2aa`.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: passed in 2 min 36 s. It re-checked all 333 member CRCs and reproduced all 1,631 samples byte-exactly with an independent parser.
- Spot check: one sample (`4341O-7498A`, `7498-4341#1`) re-parsed from raw `NOKIA_FH_1-1-2014.csv.gz`. Its 96 records match the sample bytes exactly.
- Value checks:
  - Pmin <= Pmax in every retained record.
  - No exact-duplicate samples.
  - Sibling samples on the same link are mostly the two directions (602 different-site pairs vs 44 same-site). Among time-aligned pairs, median value equality is 4% and the maximum is 0.86, so they are not copies.
  - Per-band medians run -49 to -53 dBm, with 80-90% zero Pmin deltas in every band. Bands are therefore one regime.
- Edge material: 11 samples (0.41% of values) are dead or misaligned receivers that read the noise floor (-96 to -103 dBm) almost all year. They are genuine receiver readings, not fill codes, and the driver reported no fill warnings. Records at -1 dBm: 4,791 (0.013%).
- DST: the source timestamps are local time. The 2014-03-30 02:xx slots are absent and the 2014-10-26 repeated hour is exported once, so no duplicates arise.
- Rights: confirmed CC BY 4.0 from the local `article.json` and a live fetch of the 4TU v2 API. No credentials in any script.
- Novelty:
  - `novelty.py --url` and `--terms` (microwave, CML, RAINLINK, backhaul, OpenMRG, OpenSense, rain attenuation, signal level) found no comparable recipe locally, in the registry, in the ledger or downstream.
  - `--type rf_signal_strength` lists only the LoRa indoor RSSI baseline.
  - `--instrument` and `--archive` return 0 matches.
- Minor documentation nit, not blocking: the README homogeneity notes give "about 66% / 24%" for the 37-39 / 25-26 GHz shares, while the realized per-sample shares are 74% and 19%. The exact realized counts are correct in the "Realized output" section.
