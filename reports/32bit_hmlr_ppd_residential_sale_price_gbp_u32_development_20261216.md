# HM Land Registry Price Paid category A sale price uint32 development

## Outcome

I accepted `hmlr_ppd_residential_sale_price_gbp_u32`. It holds the per-transaction sale price, in whole pounds sterling, of standard (PPD category A) residential property transfers in England and Wales. The prices come from the HM Land Registry Price Paid Data yearly files for 2006–2025. There is one native little-endian `uint32` sample per yearly publication file, in the published row order.

This is the corpus's first real-estate transaction price family at any width. The nearest monetary families are HMDA closing costs (f64), SEC 13F holding values (i64) and exchange price series (64-bit). Strict v2 places it closest to `gbif_taxon_key_u32`, at fdist 0.34, so it is not a clone.

## Source and rights

- Source: gov.uk "Price Paid Data downloads". The files are `pp-YYYY.csv` on the HM Land Registry public S3 website bucket: `prod.publicdata.landregistry.gov.uk...`, which 301-redirects to `prod1.publicdata...`.
- Files: `pp-2006.csv` to `pp-2025.csv`, 20 files totalling 3,289,549,... bytes (about 3.29 GB). All carry Last-Modified 27 Nov 2026. Per-file size, sha256 and ETag are in `downloads/<id>/observed_resources.tsv`.
- Pinning: the files are republished monthly (20th working day), so sha256 is not pinned. download.sh enforces the announced Content-Length, refuses to resume across an ETag change, and fully validates each file's structure.
- License: Open Government Licence v3.0. The gov.uk page states the PPD is released under the OGL for commercial or non-commercial use. The OGL does not cover third-party rights, and the Royal Mail/OS restrictions apply to the address data. The recipe never emits addresses, postcodes, GUIDs or dates. The required attribution ("Contains HM Land Registry data © Crown copyright and database right 2021. This data is licensed under the Open Government Licence v3.0.") is in the manifest.
- 1995–2005 are left out: all 31 years would be 5.46 GB, above the 5 GB per-candidate download cap. The exclusion is stated in the manifest and README.

## Shape and conversion

- Natural record: one yearly publication file, containing all transactions with a transfer date in that calendar year. A single transaction is one scalar, so the yearly file is the smallest meaningful boundary. Nothing is sharded, sorted or merged.
- Parser: `csv.reader`, 16 fields, a `{GUID}` in column 0. The filter keeps PPD category (index 14) == A and record status (index 15) == A. The price at index 1 must match `^[0-9]+$` and satisfy 1 ≤ p < 2^32. Invalid prices are dropped and counted, never clamped; more than 100 per file is fatal.
- Category B (repossessions, buy-to-let, non-private buyers, property type O) is a separate regime that HMLR added from October 2013. It is dropped and counted per year: 108–434 rows a year in 2006–2012, then 19,531 in 2013 rising to about 16% of rows (144k–195k) in 2017–2025, 2,345,773 in total. Category A keeps only property types D/S/T/F.
- Output: `array('I')`, little-endian. Index min/max are computed from the stored values.

## Accepted output

- Samples: 20 (one per year, 2006–2025)
- Primary values: 17,100,407
- Primary bytes: 68,401,628
- Median sample: 837,284.5 values; smallest 625,218 (2009); largest 1,326,277 (2006)
- Range: 1 to 90,000,000 GBP. Per-year medians run from £166,000 (2006) to £299,999 (2025).
- Lattice: 77.7% multiples of £1,000 and 53.95% multiples of £5,000. The £5,000 share rises from 0.42 in 2006 to 0.67 in 2025.
- 97.4% of values are above 65,535; 378 values are at or above 2^24; 362 values are below £10,000.
- Per year: 14,656–29,670 distinct values; top-value fill 0.9–2.3%.
- Dropped: 0 bad prices, 0 non-A record statuses, 2,345,773 category B rows.

## Judge checks

- Ran `python3 tools/autocollect/gate.py staging/hmlr_ppd_residential_sale_price_gbp_u32`: PASS, no warnings.
- Ran `bash staging/hmlr_ppd_residential_sale_price_gbp_u32/verify.sh` myself: PASS. The independent byte-level parser (no csv module) reproduced all 20 samples byte for byte, matched the sha256 and min/max, and matched the per-year category B counts.
- Read build.sh, verify.sh, download.sh and scripts/ppd.py. Build uses only local files. The download is curl-only and stall-based with semantic validation. No credentials.
- Decoded four sample years and then all 20 with `struct '<I'` under `/tmp/autocollect/<id>/`. The README aggregates are confirmed exactly: 77.7% / 54.0% lattice, 362 values below £10k, range 1–90M, 95.6–99.3% above u16 per year. Values look like genuine deed prices (top values 250000, 125000, 150000; heavy right tail), not a code or proxy.
- Row order is the published order. Lag-1 autocorrelation of log price is about 0 in 2006–2014 (random GUIDs), 0.15 in 2015, and 0.33–0.41 in 2016–2025 (sequential GUID batches by region). This is the publisher's natural ordering, kept as is. Unit, lattice and process are the same across years.
- Rights: opened the gov.uk downloads page and confirmed the OGL grant and that the third-party restriction covers addresses only.
- Novelty: the `novelty.py` term, type, instrument and archive checks found no Land Registry or real-estate price family locally, in the registry, the ledger or downstream. `--url` crashes with "Invalid IPv6 URL" on an existing corpus URL, so I grepped the manifests, registry and ledger by hand. Strict v2 (driver): OK, best_bf 3.227, gap_pct 0.31, nearest `gbif_taxon_key_u32` (fdist 0.3403, d_bf 0.335, c_top3 0.348); no redundant, sibling-clone, fill or interleave flags.
