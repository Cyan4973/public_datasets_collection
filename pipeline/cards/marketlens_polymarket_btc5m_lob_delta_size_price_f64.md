# Polymarket Limit Order Book, 5-Minute 'Bitcoin Up or Down' Markets, One Complete Day 2026-06-15 (Marketlens; Zenodo 10.5281/zenodo.21933084, CC BY 4.0, via HF Zenodo-ML mirror): Per-Update Absolute Level Size Replacement (shares, 2-decimal) and Level Price (YES-probability, 0.01/0.001 tick in [0,1]) from the deltas table, One Market Lifecycle per Sample, Native Parquet DOUBLE Float64

- Candidate id: `marketlens_polymarket_btc5m_lob_delta_size_price_f64`
- Width: float64
- Quantity: Primary: deltas.size, the absolute replacement size (shares, exact to 2 decimals, 0 = level removed) of one order-book price level, in exchange event order. Optional second series: deltas.price, the price of that level as a YES probability (exact to 4 decimals, mostly on the 0.01 tick).
- Source: https://huggingface.co/datasets/Zenodo-ML/Polymarket-Bitcoin-Market-2026-06-15
- Resources: https://huggingface.co/datasets/Zenodo-ML/Polymarket-Bitcoin-Market-2026-06-15/resolve/main/deltas.parquet, https://huggingface.co/datasets/Zenodo-ML/Polymarket-Bitcoin-Market-2026-06-15/resolve/main/markets.parquet, https://doi.org/10.5281/zenodo.21933084
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/Zenodo-ML/Polymarket-Bitcoin-Market-2026-06-15/blob/main/README.md
- License quote: license: cc-by-4.0 ... 'Derived from publicly available Polymarket data and released under CC BY 4.0.' ... Original License: cc-by-4.0
- Natural record: One market lifecycle: all level-update rows of one 5-minute BTC Up/Down market (market_id), in platform_timestamp_ms order as stored. 288 markets.
- Estimated samples: 288
- Estimated primary values: 41,591,670
- Estimated download bytes: 227,374,620
- Estimated primary bytes: 332,733,360
- Decode path: curl the single deltas.parquet (227 MB). Python 3.14 stdlib only: read the thrift-compact footer, then decode the ZSTD (codec 6) column chunks with compression.zstd, reading data pages v1 (PLAIN or RLE_DICTIONARY plus RLE/bit-packed def levels). Group rows by the market_id BYTE_ARRAY column and write size (and optionally price) as little-endian float64. I validated this whole path in /tmp with a ~2.6 MB range probe of row group 5 (466,136 rows decoded).
- Novelty kind: new_modality
- Measurement type: prediction_market_order_book_level_update
- Instrument line: polymarket_clob_websocket_marketlens_collector
- Archive collection: zenodo
- Novelty evidence: novelty.py --terms polymarket 'prediction market' marketlens: no match in recipes, registry, ledger, downstream or downstream_registry. The only URL overlap is the generic HF host / Zenodo-ML org: the ORFEO HPC tables come from unrelated records. The existing order_book_quotes families (Binance bookdepth/bookticker, Hyperliquid l2book u32) are crypto spot/futures books with price-scale lattices. A binary prediction-market book that is bounded to [0,1] and replays absolute level sizes is absent from the vocabulary.
- Homogeneity: One venue (Polymarket CLOB), one contract type (BTC 5-minute Up/Down), one day, one collector, and one YES-centric folding (NO-token events mapped to 1-price). size is the same unit (shares, 2 dp) across all markets, and every sample is a full open-to-resolution lifecycle. Do not add the companion World Cup record (10.5281/zenodo.21933086): it is a different market regime.
- Risks: (1) Rights chain: the depositor licenses CC BY 4.0, but the rows are captures of Polymarket's public CLOB websocket; Polymarket's own ToS are not checked. (2) Width honesty of price: only 109 distinct values in a 466k-row probe, all on the 0.01 lattice (zlib 8.2x), so a judge may call it a 7-bit code in a double. Make size primary and keep price only if the builder or judge accepts decimal-lattice doubles, as in the NADAC/FERC precedents. (3) size is a 2-decimal quantity, so it sits near the cent-lattice money cluster (cfpb/NADAC/TED). Its update dynamics are distinct, though: the same level is replaced again and again with small deltas (577.83 -> 597.83 -> 584.83), interleaved with far levels. (4) Scope is one day, but that day is the deposit's complete scope with 41.6M rows.
- Probe evidence: HF resolve URLs accept range GETs. Parsed the footer: 41,591,670 rows, 90 row groups, schema market_id/snapshot_id (BYTE_ARRAY), platform_timestamp_ms/collected_at_ms (INT64), price/size (DOUBLE), side (BYTE_ARRAY), ZSTD. Decoded row group 5 (466,136 rows, 3 markets, the largest with 197,754 rows). price: 109 distinct, top 0.99/0.01 then 0.39/0.29, zlib 8.2x, xz 12.6x. size: 108,198 distinct, 9.9% integers, range 0 to 981,779.72, zlib 2.9x, xz 4.05x. trades.parquet holds 680,994 rows in 288 row groups, consistent with 288 markets.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_64bit/scout.20261220_152819_752235.jsonl`).
