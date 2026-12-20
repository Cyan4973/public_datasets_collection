# FDIC Summary of Deposits branch-office deposits uint32 development

## Outcome

Accepted `fdic_sod_branch_deposits_kusd_u32`: the deposits booked at every branch office of every FDIC-insured institution (`DEPSUMBR`, whole thousands of US dollars, as of June 30). There is one sample per annual Summary of Deposits survey, 1994-2026, stored as native little-endian `uint32`.

The first judge pass asked for text-only repairs: the yearly maximum had been attributed to the wrong office, and the ID zero-padding scope was wrong. Repair cycle 1 changed documentation only. The scripts, pins and sample bytes are unchanged, and every corrected figure has been checked against the downloaded shards.

No FDIC source exists in the local corpus, the registry or the downstream corpus. The nearest local relatives on the bytes are `sec_midas_stock_day_cancel_messages_u32` (Strict v2 nearest, fdist 0.33) and `census_cbp_county_naics_annual_payroll_kusd_u32` (the closest in meaning).

## Source and rights

- **Source:** FDIC BankFind Suite API, `https://api.fdic.gov/banks/sod` (anonymous, no key; `banks.data.fdic.gov` redirects here).
- **Index served on 2026-12-20:** `sod_1789738734553`, 2,898,836 rows for YEAR 1994-2026.
- **License:** U.S. public domain. FDIC's DCAT catalog `https://www.fdic.gov/data.json` covers dataset "Branch Office Deposits", distribution "Branch Office Deposits API" (accessURL `https://api.fdic.gov/banks/sod`). It declares `"license": "https://www.usa.gov/publicdomain/label/1.0/"` and states that the distribution "may be copied, published, distributed, transmitted, cited, and adapted". The same label covers the CSV distribution.
- **Personal data:** none. The data is regulatory, about institutions and branches.

## Shape and conversion

- **Natural record:** one annual SOD survey, i.e. all branch offices as of June 30 of that year. A whole survey year is the published unit; a single institution's branch list is far below the median floor.
- **Download:** the API caps each request at 10,000 rows, and offset paging is not deterministic (`sort_by=ID` is rejected and CERT sorts have ties). `discover.py` therefore bisects CERT over [0, 99999] per year into 599 shards of at most 10,000 rows, and each shard is fetched in one JSON request. Each shard must:
  - echo the exact filter;
  - match its pinned `meta.total` and row count;
  - have fields exactly `CERT, BRNUM, DEPSUMBR, ID`, all integers;
  - have IDs equal to (YEAR, CERT, BRNUM); zero-padded CERTs, which appear only in part of the 2022 survey, are accepted;
  - have unique (CERT, BRNUM) pairs;
  - have DEPSUMBR within uint32.

  Year totals must equal the pins, which add up to the API grand total.
- **Build:** a year's shards are concatenated and sorted by (CERT, BRNUM) as integers. DEPSUMBR is written unchanged as LE uint32. Nothing is dropped and there are no missing values; null, negative or non-integer values are fatal. Zeros, for offices that hold no deposits, are kept.
- **Emitted series:** only DEPSUMBR. CERT and BRNUM are opaque IDs used only for ordering and checks.

## Accepted output

- Samples: 33 (survey years 1994-2026, every year the API offers)
- Primary values: 2,898,836
- Primary bytes: 11,595,344
- Minimum sample: 75,859 values (2026)
- Median sample: 86,577 values
- Maximum sample: 99,550 values (2009)
- Distinct values overall: 321,662
- Zeros: 112,727 (3.9%)
- Values above 65,535: 842,259 (29.1%; 13.1% in 1994, 58.4% in 2026)
- Overall maximum: 759,452,554 (CERT 628, BRNUM 544, 2026)
- Aggregate SHA-256 of the samples concatenated in year order: `11a42f9cbf9dca3c30f023a76f0ada0a3fa2a95c69849aa2eaeddaff41b9e868`
- Download: 599 JSON shards, 239,293,051 bytes

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I re-ran `verify.sh` and it passed. The independent reader re-derived every sample byte for byte.
- **Local-only build:** `build.sh`, `sod.py build` and `verify_sod.py` make no network calls.
- **Bytes:** decoded with `struct`.
  - Medians rise from 22,654 (1994) to 81,026 (2026).
  - Yearly sums recomputed from the shards are $3.16T (1994), $7.68T (2010), $18.14T (2022) and $17.27T (2023). These match US domestic deposit totals, which confirms the $1,000 unit.
  - Byte 2 is used in 13-58% of values, so uint32 is not hollow.
  - The most common non-zero value (1) appears under 100 times.
  - Fewer than 0.4% of values equal the previous year's value at the same position.
- **Corrected text checked against the shards:**
  - BRNUM 0 holds its bank's largest value in 77.3-87.2% of multi-office institutions (7,173 of 8,230 in 1994; 2,718 of 3,515 in 2026).
  - The yearly maximum is BRNUM 0 in 1994-2004 and 2012-2014 (CERT 7213, 628, 624, 27374); CERT 628 BRNUM 3586 in 2005-2011 and 2015-2018; and CERT 628 BRNUM 544 in 2019-2026.
  - CERT 628's BRNUM 0 is 0 from 2005 to 2026.
  - Zero-padded CERT IDs appear only in 2022 (42,277 of 79,172 rows).
- **Rights:** I fetched `fdic.gov/data.json` myself and confirmed the public-domain label on the exact API distribution.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` returns 0 matches each.
  - Term searches hit only this candidate.
  - The full-URL check crashes on an unrelated recipe URL (a tool bug), so I grepped manually. `fdic.gov` appears in no accepted manifest, registry row or downstream u32 directory. The only other mention is an unaccepted exploratory staging batch that probed the institutions endpoint.
- **Strict v2 (driver):** OK. best_bf 1.82, top op `zl.sparse_num`, gap -3.59%, nearest fdist 0.33. There are no redundant-series, sibling-clone, fill or interleave warnings.
- **Caveats:**
  - Consecutive survey years are related (the same banks), though not duplicated.
  - Any FDIC revision makes `download.sh` fail on count drift until `discover.py` is rerun and the pins updated.
