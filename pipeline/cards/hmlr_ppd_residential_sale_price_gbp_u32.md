# HM Land Registry Price Paid Data (England and Wales, OGL v3.0): Per-Transaction Property Sale Price in Whole GBP from the Yearly pp-YYYY.csv Files, One Calendar Year per Sample, UInt32

- Candidate id: `hmlr_ppd_residential_sale_price_gbp_u32`
- Width: uint32
- Quantity: Price paid for a property transfer lodged for registration, in whole pounds sterling, as published (column 2 of the PPD CSV). Native integer GBP with strong round-number lattice motifs: in a pp-2016 range sample of 8,584 rows, 78% are multiples of 1000, 90% multiples of 500, 52% multiples of 5000, and 98% exceed 65535, so the upper bytes are genuinely used. The range ran from 7,500 to 3,250,000.
- Source: https://www.gov.uk/government/statistical-data-sets/price-paid-data-downloads
- Resources: http://prod.publicdata.landregistry.gov.uk.s3-website-eu-west-1.amazonaws.com/pp-1995.csv, http://prod.publicdata.landregistry.gov.uk.s3-website-eu-west-1.amazonaws.com/pp-2016.csv, http://prod.publicdata.landregistry.gov.uk.s3-website-eu-west-1.amazonaws.com/pp-2025.csv
- License: Open Government Licence v3.0 (Price Paid Data); address fields carry Royal Mail/OS third-party restrictions but are not kept
- License evidence: https://www.gov.uk/government/statistical-data-sets/price-paid-data-downloads#using-or-publishing-our-price-paid-data
- License quote: Price Paid Data is released under the Open Government Licence (OGL)... Under the OGL, HM Land Registry permits you to use the Price Paid Data for commercial or non-commercial purposes. However, OGL does not cover the use of third party rights... Price Paid Data contains address data processed against Ordnance Survey's AddressBase Premium product
- Natural record: One yearly publication file pp-YYYY.csv: all transactions with a completion date in that calendar year, kept in file row order (transaction-GUID batches). Price is the only kept field.
- Estimated samples: 31
- Estimated primary values: 31,000,000
- Estimated download bytes: 5,464,423,904
- Estimated primary bytes: 124,000,000
- Decode path: curl the plain CSV (S3 website, HEAD and Range supported) -> Python csv.reader. Column index 1 is the price as an integer string -> struct.pack('<I'). Reject rows with fewer than 16 fields or a price >= 2^32. Optionally keep PPD category column 15 == 'A' (standard price paid) only, since about 3% are category B additional/non-standard transfers. Pure stdlib.
- Novelty kind: new_source
- Measurement type: real_estate_transaction_price
- Instrument line: HM Land Registry title registration (transfers for value lodged for registration)
- Archive collection: hm_land_registry_price_paid
- Novelty evidence: novelty.py --terms 'price paid' 'land registry' odometer mileage: no matches in recipes, registry, ledger, downstream or downstream_registry. --type real_estate_transaction_price --archive hm_land_registry_price_paid: 0 and 0. A grep of datasets/, attempts/dataset_status.tsv and pipeline/candidates.tsv for landregistry/'land registry' found nothing. The vocabulary has no property or real-estate price type. The closest are financial_price_series (exchange-traded) and consumer_loan_cost_amounts (HMDA f64, 64-bit). (novelty.py --url crashes with 'Invalid IPv6 URL' inside url_matches on an existing corpus URL, so only the term checks ran.)
- Homogeneity: One quantity (transaction price, GBP), one unit and one process (registered transfers for value) across all years. Nominal prices drift upward over 1995-2025 (inflation), but the lattice and unit stay the same. If the builder wants the tightest regime it can restrict to category A; otherwise A and B are both 'price paid' and B is only about 3%.
- Risks: (1) Full 1995-2025 download is 5.46 GB (31 files of 108-239 MB), so under a tighter cap use evenly spaced years or 2015-2025 (11 files, about 1.95 GB, about 11M values). (2) Address fields carry third-party rights: never emit them, keep only price. (3) Round-number lattice: the data is very compressible, which is the intended regime, but a judge should see it as a genuine lattice and not a widened code. About 2% of values are below 65536, so it is not hollow. (4) Yearly files are re-published monthly (Last-Modified 2026-11-27), so pin sizes and sha256 in download.sh.
- Probe evidence: HEAD 200 for all 31 yearly files pp-1995..pp-2025 (sizes summed to 5,464,423,904 bytes, e.g. pp-2016 181,690,195, pp-2025 174,982,097). A 400-byte range GET on pp-2023 returned 16-field CSV rows, e.g. '"{01EB45F0-...}","208000","2023-06-14 00:00",...,"A","A"'. A 1.5 MB range GET on pp-2016 gave the lattice stats above, with category B at 3.05%. License text came from the gov.uk downloads page.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_090322_592159.jsonl`).
