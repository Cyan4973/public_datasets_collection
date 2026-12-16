# Azure Functions Blob Access Trace 2020 (Faa$T, CC BY 4.0): Per-Access Blob Object Size in Bytes (BlobBytes) for about 45M Serverless Storage Reads/Writes, Nov 23 - Dec 2020, UInt32

- Candidate id: `azure_functions_blob2020_blob_bytes_u32`
- Width: uint32
- Quantity: Size in bytes of the Azure Blob object touched by each serverless function access (BlobBytes). Heavy-tailed from tens of bytes to tens of MB, with strong repeated-value motifs per app (e.g. 327 B, 305 B, 36 B). About 19% exceed 65535.
- Source: https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsBlobDataset2020.md
- Resources: https://github.com/Azure/AzurePublicDataset/releases/download/dataset-functions-blob-2020/azurefunctions_dataset2020_azurefunctions-accesses-2020.csv.bz2
- License: CC-BY-4.0
- License evidence: https://github.com/Azure/AzurePublicDataset/blob/master/AzureFunctionsBlobDataset2020.md
- License quote: The data is made available and licensed under a CC-BY Attribution License (https://github.com/Azure/AzurePublicDataset/blob/master/LICENSE). By downloading it or using them, you agree to the terms of this license.
- Natural record: One sample = all accesses of one AnonRegion on one UTC day (from the Timestamp ms column), in file order. Builder should check the region x day count and fall back to per-region samples if days are sparse.
- Estimated samples: 60
- Estimated primary values: 45,000,000
- Estimated download bytes: 900,450,549
- Estimated primary bytes: 180,000,000
- Decode path: bz2.BZ2Decompressor streams the single .csv.bz2. Split each line on ',' and take column 8 (BlobBytes, printed as '1938488.0', always integral in the probe) -> int -> struct.pack('<I'). Rows with values >= 2^32 are counted and dropped, or the recipe is moved to u64 if they are non-trivial. Timestamp and AnonRegion are used only for grouping.
- Novelty kind: new_quantity
- Measurement type: storage_object_access_size
- Instrument line: Azure Functions runtime blob-binding access logging
- Archive collection: azure_public_dataset
- Novelty evidence: There is no object-size or blob-size quantity in --vocabulary or --list-width 32. The closest storage family is alibaba_ebs2020_block_io_offsets_u64 (block offsets, 64-bit, different process). The URL check matched only the Azure release-tag prefix.
- Homogeneity: One quantity (object size in bytes) and one service (Azure Functions blob bindings). Read and write accesses are both object sizes; if zlsim shows them as distinct regimes, the builder could split into read/write series. IDs, ETags and types are excluded (opaque IDs = proxies).
- Risks: Sizes are integral but printed as floats; verify every value is integral. The tail may hold a few blobs > 4 GiB (probe max 63 MB in the first 50k rows). File order is not globally time-sorted, so day grouping needs a pass. bz2 decompression of about 900 MB is CPU-heavy but stdlib-only. Row count is estimated from the 1 MB head (49,890 rows/MB).
- Probe evidence: One-byte range GET gave content-range bytes 0-0/900450549. A 1 MB range decompressed with bz2 to 49,890 rows: the header matches the doc, BlobBytes max 62,996,680, 19.2% > 65535, 0 non-integral values, top values 327 (18,279x), 305, 36, 195, 1065, 256.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_213532_674097.jsonl`).
