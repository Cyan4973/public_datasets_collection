# ECMWF IFS ENS tpg1 exceedance-probability uint8: development report

## Outcome

Accepted `ecmwf_opendata_enfo_tpg1_exceedance_probability_grib_u8`, built from the ECMWF real-time open-data replica on AWS (`s3://ecmwf-forecasts`, 0p4-beta stream).

Each sample is one complete global field of the ECMWF IFS ENS (51-member) **event probability that total precipitation over forecast hours 0-24 exceeds 1 mm**: ECMWF short name `tpg1`, GRIB2 product template 4.9, parameter 0/1/52, probability type 3, lower limit 1 kg m-2. The values are the stored GRIB2 data-representation template 5.0 codes: 8 bits per value, R=0, E=-1, D=0. So probability (%) = code x 0.5, and codes run from 0 to 200.

This family is distinct from the accepted `ecmwf_opendata_ifs_vo500_grib_u16`. That recipe takes the HRES `oper` stream, 500 hPa relative vorticity, at 16 bits, from different files. This recipe takes the ensemble-probability (`enfo` `ep`) files, which had never been ingested, at 8 bits.

## Source and rights

- Source: `https://ecmwf-forecasts.s3.eu-central-1.amazonaws.com/<yyyymmdd>/<hh>z/0p4-beta/enfo/<yyyymmdd><hh>0000-240h-enfo-ep.grib2`. Each message is range-fetched using the `_offset`/`_length` from the matching JSON-lines `.index`. The CloudFront mirror `d2zvc0wgha4k2l.cloudfront.net` is used alternately.
- Window: 2023-01-18 00z (first run in the bucket) to 2023-06-27 00z (last run before IFS 48r1, after which the open data is CCSDS template 5.42). The window holds 321 runs.
- Realized: 308 runs. The 13 runs from 2023-04-26 12z to 2023-05-02 12z are not published upstream (the `.index` returns HTTP 404), are listed in `missing_runs.tsv`, and are never substituted.
- Download: 125,088,964 bytes of messages (308 x 406,133) plus 100,862,869 bytes of `.index` files; 226,027,723 bytes on disk.
- License: CC BY 4.0, plus the ECMWF Terms of Use, with attribution to ECMWF. The bucket's `enfo/LICENCE.txt` points to https://apps.ecmwf.int/datasets/licences/general/, which says: "This data product is published under a Creative Commons Attribution 4.0 International (CC BY 4.0)". It allows redistribution and adaptation for any purpose, including commercial use, provided ECMWF is credited.

## Shape and conversion

- Natural record: one GRIB2 message, i.e. one global 0.4-degree field (900 x 451 = 405,900 points, no bitmap) for one ENS run.
- The pure-stdlib parser walks sections 0-8 and asserts every pinned field. Any deviation is fatal in download, build and verify:
  - Section 0: edition 2, discipline 0.
  - Section 1: centre 98, type of data 8.
  - Section 3: grid template 3.0, 900x451, corners 90/180/-90/179.6, scanning mode 0.
  - Section 4: PDT 4.9, parameter 1/52, generating process 5, probability type 3 with lower limit 1, one 24 h accumulation ending at reference + 24 h.
  - Section 5: DRT 5.0, 8 bits, R=0.0, E=-1, D=0.
  - Section 6: bitmap indicator 255.
  - Section 7: 405,905 bytes, all codes 200 or below.
- Section 7 octets 6..405,905 are written unchanged as uint8, row-major 451 x 900 from north to south and eastward from 180 degrees. They are not rescaled, so the 0.5 % lattice is preserved.
- Selection: one parameter, one threshold, one window. Other thresholds (tpg5..tpg100), other windows, the 10fgg* gust probabilities and the 16-bit ptsa_* products are never fetched.

## Accepted output

- Primary series: `tpg1_0_24h_probability_codes_u8` (uint8, native_numeric)
- Samples: 308 (155 at 00z, 153 at 12z)
- Values and bytes per sample: 405,900
- Primary values: 125,017,200
- Primary bytes: 125,017,200
- Distinct codes: 201 in every sample
- Share of code 0 per sample: 0.328-0.440
- Share of code 200 per sample: 0.148-0.198
- Aggregate decoded SHA-256 (samples concatenated in index order): `dad6749f417290f23f7d607597c5dd55cb78bc74e53baf62cc19cefa0371ca06`
- Strict v2: OK. Packing ratio (best_bf) 2.45, top operation `zl.delta_int`, gap_pct +2.65. The nearest family is `sevir_vil_storm_events_u8` (fdist 0.293, d_bf 0.13, c_top3 0.133), which is not a clone. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (308 samples, median 405,900 values, width 8).
- `bash staging/<id>/verify.sh` re-run by me: passed. It reports 308 samples, 125,017,200 bytes, 13 missing runs and 201 distinct codes per field. Verify is an independent section walker that compares every sample byte-for-byte with section 7 and checks that the scope is fully accounted for.
- build.sh reads only local `.data/downloads` files and re-checks each message's SHA-256. All network I/O is curl in download.sh. No credentials appear in any script.
- Independent decode: my own struct-based GRIB2 walker on 4 messages across the window confirmed PDT 4.9, cat/num 1/52, probability type 3 with lower limit 1, R=0, E=-1 (raw 0x8001), D=0 and 8 bits. In all four, sample equals section-7 payload.
- Byte statistics on 6 samples:
  - Codes span 0-200 and all 201 values occur.
  - Among codes other than 0 and 200, about half are even, so there is no hidden coarser lattice.
  - The north-pole row is constant, the rows near the south pole are 0 and the tropics are wet: the field is physical.
  - Consecutive runs share 44-48 % identical bytes with a mean absolute difference of about 27 codes, so they are not near-duplicates.
  - All 308 sample hashes are unique.
- Missing runs: the bucket listing for prefix `20230427/` returns KeyCount 0, a range probe of the 2023-04-28 00z `.index` returns 404, and the accepted vo500 recipe records the same 2023-04-27..05-02 gap. The gap is upstream.
- Licence: I opened the ECMWF general licence page myself; it states CC BY 4.0 and allows commercial use.
- Novelty:
  - My grep of `datasets/` and `staging/` manifests found only vo500 on this host.
  - `novelty.py --url` crashes with an IPv6 parse error raised on some other recipe's URL. This is a tooling bug to fix separately, not a fault of this candidate; I did the host match by grep instead.
  - `--terms` found nothing downstream; the `enfo` hits are substring noise from unrelated recipes.
  - `--type/--instrument/--archive` returned 0 matches.
  - No 8-bit NWP probability family exists downstream.
