# RDW Open Data 'Gekentekende voertuigen' (Netherlands Vehicle Authority national vehicle register, Public Domain): Per-Passenger-Car Catalog List Price incl. VAT/BPM (catalogusprijs, whole euros, 1 to ~9.7M), Register-Key (kenteken) Order, One First-Admission Year (datum_eerste_toelating 2005-2025) per Sample, UInt32

- Candidate id: `rdw_gekentekende_voertuigen_catalogusprijs_eur_u32`
- Width: uint32
- Quantity: Manufacturer catalog list price (euros, integer) of each registered passenger car (voertuigsoort = 'Personenauto') as recorded in the Dutch national vehicle register
- Source: https://opendata.rdw.nl/Voertuigen/Open-Data-RDW-Gekentekende_voertuigen/m9d7-ebf2
- Resources: https://opendata.rdw.nl/resource/m9d7-ebf2.csv?$select=kenteken,catalogusprijs&$where=voertuigsoort='Personenauto' AND datum_eerste_toelating_dt between '2023-01-01T00:00:00' and '2023-12-31T23:59:59'&$order=kenteken&$limit=50000, https://opendata.rdw.nl/api/views/m9d7-ebf2.json
- License: Public Domain (RDW Open Data)
- License evidence: https://opendata.rdw.nl/api/views/m9d7-ebf2.json
- License quote: Socrata view metadata for m9d7-ebf2 ('Open Data RDW: Gekentekende_voertuigen', attribution 'Team Open Data RDW'): "license": {"name": "Public Domain"}, "licenseId": "PUBLIC_DOMAIN"
- Natural record: The register has no file partitions. One sample = all passenger cars whose first admission date falls in one calendar year (the same year-partitioned table convention as the accepted hmlr_ppd / FDIC / EUTL recipes). Values in kenteken (registration key) order; kenteken is used only for keyset paging/ordering and is not emitted.
- Estimated samples: 21
- Estimated primary values: 8,500,000
- Estimated download bytes: 160,000,000
- Estimated primary bytes: 34,000,000
- Decode path: curl the Socrata SODA CSV endpoint with $select=kenteken,catalogusprijs, a year/vehicle-type $where and $order=kenteken. Page by keyset ($where kenteken > last, $limit 50000), so no deep $offset is needed. Then use Python csv.reader, int(catalogusprijs) and skip empty cells (the null policy is documented). Pack as little-endian uint32 with struct.
- Novelty kind: new_source
- Measurement type: vehicle_catalog_list_price
- Instrument line: rdw_kentekenregister
- Archive collection: opendata.rdw.nl/m9d7-ebf2
- Novelty evidence: novelty.py --terms rdw catalogusprijs kenteken opendata.rdw: no recipe, registry, ledger or downstream match (the only 'rdw' hits are substring noise in unrelated ids). --type vehicle_catalog_list_price: 0. --archive opendata.rdw.nl: 0. The vocabulary has vehicle_odometer_reading (DVSA MOT u32) and vehicle_axle_load, but no vehicle price or register attribute. The nearest byte-level neighbour is likely hmlr_ppd_residential_sale_price_gbp_u32 (per-transaction house prices, u32).
- Homogeneity: Single vehicle class (Personenauto), single unit (whole euros, incl. VAT and BPM), single register field and generation process. Per-year partitions only. Exclude pre-2005 years: catalog price is populated for under 1% of cars then (2004: 1,031 of 172,598). 2005-2009 are partially populated (83k-228k of 205k-352k cars). 2010-2025 are about 99% populated (430k-572k values per year).
- Risks: (1) Strict v2: may sit close to hmlr_ppd sale price u32 (both heavy-tailed u32 prices per year). The difference is that RDW prices are not rounded to thousands and repeat exact model-variant prices (2023 slice: 24.6k distinct in 50k, top value 44,882 x1,748, zlib 1.64x), but this is unmeasured. (2) Live register, updated daily: values for a year drift slightly as vehicles are added or corrected, so download.sh should record the fetch date, row counts and a SHA-256 and verify against them. (3) A few implausible values (1, 40, 55 euros) are register data errors; keep them as-is with no clipping. (4) 2026 is an incomplete year, so exclude it or label it partial.
- Probe evidence: API live (HTTP 200). Aggregate query: count(catalogusprijs)=10,386,874 of 16,917,097 vehicles, min 1, max 9,689,076. Per-year Personenauto counts with price: 2010 429,626 / 2011 500,983 / ... / 2019 572,393 / 2023 495,124 / 2025 458,764. Fetched a 50,000-row 2023 slice ordered by kenteken (853 KB CSV): 49,947 prices, range 885-753,584, 21.0% > 65,535 (genuine upper-byte use), 24,593 distinct, zlib -9 ratio 1.64, 1.8% equal adjacent values.

Proposed by the autocollect scout on 2026-12-21 (transcript `.data/pipeline/logs/scout_32bit/scout.20261221_123737_824492.jsonl`).
