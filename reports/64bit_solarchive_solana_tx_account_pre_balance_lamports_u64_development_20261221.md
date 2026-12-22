# Solana transaction account pre-balance uint64 development

## Outcome

Accepted `solarchive_solana_tx_account_pre_balance_lamports_u64`. It holds the exact native uint64 lamport balances of every account referenced by every non-vote Solana mainnet-beta transaction, read just before execution (`balance_changes[].before`, which is Solana `meta.preBalances`). It covers five complete UTC days of October 2020.

This is the first Solana material in the corpus. Blockchain is already covered:
- Ethereum validator balances (`xatu_beacon_validator_balances_gwei_u64`)
- EIP-1559 fee bids (`awsbc_eth_tx_eip1559_fee_bids_wei_i64`)
- Bitcoin output amounts
- USDC transfer values

None of these is a per-transaction account-state snapshot. Solana's state is dominated by the rent-exempt lattice (rent-exempt minimum = 6,960 × (128 + data bytes)) and by 1-lamport program accounts. Strict v2 rates the series STRONG. Its nearest family is `sec_fsd_..._shares_authorized_i64` at fdist 0.42 (d_bf 0.65, gap_pct +3.72).

## Source and rights

- Source: Hugging Face dataset `solarchive/solarchive`, pinned at commit `6588cad2832e62be03972ac80d69c6af11d631c8`, paths `txs/<day>/NNNNNNNNNNNN.parquet` (DuckDB v1.4.2 writer, Snappy, PLAIN FLBA data pages v1).
- Upstream: Google BigQuery public dataset `crypto_solana_mainnet_us`.
- License: CC BY 4.0.
  - The card's front matter says `license: cc-by-4.0`.
  - Its License section says: "This dataset is licensed under CC BY 4.0 ... Use commercially; Modify and redistribute ... Attribution required: "Data from SolArchive.org"".
  - The attribution is in the manifest citation.
  - `download.sh` re-checks these statements on every run.
- Google's Blockchain Analytics documentation lists the Solana dataset with no dataset-specific license, only Pre-GA service terms.
- The rights therefore rest on SolArchive's explicit grant on the exact Parquet objects. This matches earlier acceptances of repackager licenses (xatu CC BY 4.0, awsbc MIT-0) for public-ledger facts.
- Only balance integers are fetched and emitted. No pubkeys, signatures or logs are fetched or emitted.

## Shape and conversion

- **Natural record.** One complete UTC-day transaction partition, meaning all of its part files. Day completeness is pinned against each partition's `index.json` (names, sizes, SHA-256).
  - Smaller units are below the floor or arbitrary. A transaction holds 3-19 values and an October 2020 block about 180. Part files and row groups are hash shards.
  - `awsbc_eth_tx_eip1559_fee_bids_wei_i64` uses the same record kind.
- **Fetch.** Range GETs fetch each Parquet footer (SHA-256 pinned) and only the `balance_changes.list.element.before` column chunk of each of the 94 row groups. Every response must carry the pinned CDN ETag and object size.
  - That is 291,389,278 bytes fetched out of 3,058,699,559 bytes of part files.
- **Decoder.** Pure-stdlib Thrift-compact, Snappy and RLE/bit-packed level decoding, with max repetition level 1 and max definition level 4.
  - It has a synthetic self-test that covers null and empty lists, dictionary pages, overflow, v2 pages and negative cases.
- **Value conversion.** Each FLBA(16) big-endian DECIMAL(38,9) unscaled integer must be non-negative, an exact multiple of 10^9, and give a quotient below 2^64. The quotient is the native Solana u64 lamport count, written little-endian.
- **Missing values.** A null element or a null `before` is fatal. Null or empty lists contribute nothing; none occurred.
- **Order.** Part files in name order, row groups in file order, rows in order, list elements in order. The upstream hash-sharded row order is kept.
- **Day selection.** Deterministic: the smallest days of 2020-10-07..20 by slot count, taken while the output stays within the 1 GB cap. The next day, 2020-10-16, would bring the total to 1.18 GB.
- **Excluded series.** `after` is excluded as a near-clone sibling.

## Accepted output

| Day | Values | Transactions | Distinct | Top value share (2,039,280) | > 2^32 | Max | SHA-256 |
|---|---|---|---|---|---|---|---|
| 2020-10-07 | 23,115,428 | 2,635,063 | 2,643,422 | 14.9% | 22.1% | 45,210,147,693,423,200 | `647615894ef1…61ed5d` |
| 2020-10-15 | 29,525,939 | 2,933,142 | 2,944,841 | 19.2% | 19.6% | 26,156,559,788,238,757 | `fdeb972e145a…8ececf` |
| 2020-10-17 | 23,528,213 | 2,252,378 | 2,263,319 | 19.9% | 19.4% | 25,630,337,044,348,840 | `7c59f13eff49…c0ece2` |
| 2020-10-18 | 19,410,652 | 1,849,736 | 1,855,816 | 20.3% | 19.0% | 25,192,761,781,799,676 | `932a569549a1…f38f49` |
| 2020-10-19 | 21,923,079 | 2,069,031 | 2,078,846 | 20.8% | 18.5% | 25,158,522,319,839,286 | `8f415bdb8b78…75dc70` |

- Primary samples: 5
- Primary values: 117,503,311
- Primary bytes: 940,026,488
- Median sample: 23,115,428 values
- Minimum value: 0 on every day
- Transactions without balance changes: 0

## Judge checks

- **Mechanics.** `gate.py staging/<id>` passes with no warnings.
- **Reproducibility.** I re-ran `verify.sh` (81 s).
  - The self-test passes, the independent `>qQ` re-derivation matches byte-exact on all 5 days, and the index fields and manifest totals agree.
  - The build and verify scripts read only local files and contain no network code or credentials.
- **Bytes.** I unpacked all 5 samples with stdlib `array` and `struct`.
  - The log10 distribution is bimodal: about 10% are 0 or 1, about 34% sit in the 1e6 decade, about 23% in the 1e9 decade, and 8% and 3% in the 1e13 and 1e14 decades.
  - 2.3-3.6% of values exceed 2^48, so the width is honest.
  - I checked one raw 16-byte DECIMAL by hand.
  - Rent-exempt motifs match account sizes: 2,039,280 is the 165-byte SPL token account, 23,357,760 the 3,228-byte Serum OpenOrders, and 3,591,360 the 388-byte Serum market account.
- **Structure.** I decoded a full chunk's repetition levels.
  - Lists hold 3-19 accounts, mostly 6, 10, 14 or 16.
  - About 78% of transactions follow 8 Serum-era bot templates. In those, the fee-payer balance is the per-transaction high-entropy value.
  - The interleave advisory at lag 3 is this template periodicity in a stream of one quantity with variable-length lists. It is not multi-component interleaving, and splitting by position would be undefined.
- **Duplication.** Over full-day record decodes, duplicate transaction tuples are 0.06% (10-18) and 0.00% (10-19). Only 421 of about 2M distinct values above 2^32 recur between adjacent days. There is no export duplication and no cross-sample near-duplication.
- **Rights.** I read the pinned card myself (it covers the whole repository, including `txs/`) and checked Google's Blockchain Analytics documentation (no dataset license stated).
- **Novelty.**
  - `novelty.py --terms` finds no Solana, SolArchive or lamports in recipes, registry, downstream or downstream_registry.
  - `--url` crashed on a pre-existing recipe URL (a tooling bug), so I grepped `datasets/`, the registry, the audit and the staging tree by hand and found nothing.
  - `--type/--instrument` match nothing for this type or instrument.
  - The vocabulary shows blockchain coverage but no account-balance snapshot type.
- **Residual weakness.** The 5 samples come from one bot-dominated two-week window, so diversity across samples is limited. More whole days cannot fit under the 1 GB cap, and smaller units are not natural records, so this is accepted as the best feasible shape rather than repaired.
