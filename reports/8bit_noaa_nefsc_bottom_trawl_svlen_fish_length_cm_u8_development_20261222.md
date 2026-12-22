# NOAA NEFSC bottom-trawl SVLEN fish length (integer cm) uint8 development

## Outcome

Accepted `noaa_nefsc_bottom_trawl_svlen_fish_length_cm_u8`. It holds the measured body length, in whole 1-cm classes, of every length-frequency record (SVLEN `LENGTH`) of the NOAA Northeast Fisheries Science Center standardized Fall (1963-2025) and Spring (1968-2026) bottom-trawl surveys of the Northeast US shelf. Values are stored as uint8 in published row order, one sample per survey cruise (`CRUISE6`).

This is a new quantity in the corpus. The two accepted trawl-survey recipes are both ICES DATRAS: `ices_datras_hl_catch_category_weight_g_u32` holds per-haul catch weight and `ices_datras_ca_otolith_age_rings_i8` holds otolith age. Neither emits body length, and no fish-length family exists locally or downstream at any width. The only other NEFSC recipe, `noaa_nefsc_sbnms_maru_hydrophone_i16`, is hydrophone audio from a different archive.

## Source and rights

| resource | bucket object (nmfs_odp_nefsc) | generation | bytes | GCS md5 (b64) |
|---|---|---|---|---|
| Fall (InPort 22560) | `PARR/PEMAD/ESB/22560/22560_NEFSCFallFisheriesIndependentBottomTrawlData.zip` | 1773259069591344 | 24,733,173 | `jk215g2WGeJnOfegLQf35w==` |
| Spring (InPort 22561) | `PARR/PEMAD/ESB/22561/22561_NEFSCSpringFisheriesIndependentBottomTrawlData.zip` | 1782398640410418 | 21,997,123 | `kN4zrB3GWw3PU0tUMXZE3A==` |
| Support tables | `PARR/PEMAD/ESB/SVDBS/SVDBS_SupportTables.zip` | 1678463161517223 | 28,344 | `AbcEfWoXKHctxz1n3epmHA==` |

- SHA-256: Fall `c7b64da8a53909f605e5ad2b6a0e0a2d409d3de9fbe23ec5fa9a96b22ed669cd`, Spring `f273e8bbb56dcf8360e7df065b94f8dabaa3f2ea89111807951dea77c3eb65fd`.
- Access: public anonymous GCS bucket, fetched by `?generation=` with size and MD5 checks, so in-place refreshes by NEFSC cannot silently change the samples.
- Rights: this is a U.S. Government work (NOAA NMFS NEFSC), public domain under 17 U.S.C. 105.
  - Both InPort records list these exact objects as Distribution 1 and 2.
  - Both answer "Do these Data Comply with the Data Access Directive?: Yes" and "Is Access to the Data Limited Based on an Approved Waiver?: No".
  - Data Use Constraints only ask users to read the metadata and suggest acknowledging NOAA/NMFS/NEFSC.
  - The generic "Available to qualified researchers / formal request" procedure covers non-public extras ("Additional non-representative tows are available upon request only"). Its own step 4 directs requesters to data available online.
- Field semantics (InPort entity for `UNION_FSCS_SVLEN.LENGTH`): "Measured length of species in centimeters (cm). Measure method differs by species."

## Shape and conversion

- Natural record: one survey cruise (`CRUISE6`), restricted to `SVDBS_CRUISES` `PURPOSE_CODE` 10 of the zip's season. Each sample holds all SVLEN rows of that cruise, in published order (station > species > catch sex > ascending length). Each catch group is therefore an ascending run of length classes that resets at the next group.
- Conversion: `csv.reader` over `zipfile.open` (latin-1). `LENGTH` is parsed as an integer and appended as one uint8 per row. `EXPNUMLEN`, SVBIO and SVCAT are not emitted.
- Lattice policy, identical in build and verify:
  - Species with at least 1% non-integer `LENGTH` values are excluded whole: American lobster 301 (98,226 rows), northern shrimp 306 (57,371), Jonah crab 312 (17,789), ocean quahog 409 (87) and ridged slipper lobster 302 (81). Together that is 173,554 rows, 5.13% of 3,383,054 in-scope rows.
  - In the 628 kept species (626 with integer-cm rows in scope), 26 non-integer values, 10 zeros and 28 values above 255 (large sharks and sturgeon, up to 914 cm) are dropped and counted, never rounded or clamped. That is 64 rows, 0.002%.
  - Caps: total drops at most 8%, row-level drops at most 1%.
- Scope excluded: the Winter, Summer, scallop and shrimp survey zips, because they use different gear and targets.
- Vessel and gear: the 2009 change (Albatross IV/Delaware II with the Yankee 36 trawl, then Bigelow with the 4-seam 3-bridle net) changes selectivity, not unit or lattice. Per-station vessel codes are recorded in the index. Known nit: the index `era` label reads "henry_b_bigelow" for FALL 201704 and SPRING 202602, which SVSTA records as vessel `PC` (Pisces). It also reads "albatross_iv_delaware_ii" for the 1972-73 cruises, which partly used `AT` (Atlantic Twin). The `vessels` counts themselves are exact. This affects auxiliary metadata only.

## Accepted output

- Primary samples: 121 (62 Fall 196307..202504, with no Fall 2020; 59 Spring 196803..202602)
- Primary values and bytes: 3,209,436 (uint8)
- Sample size: minimum 8,782 (Spring 202302, 77 stations), median 24,080, maximum 50,724 values. Median 21,966 for the 87 pre-2009 cruises and 40,750 for the 34 cruises from 2009.
- Stored values: 1..255 with 249 distinct values (missing: 209, 223, 225, 239, 241, 251). 13.2% are 10 cm or less, 70.6% are 11-50, 15.6% are 51-100, 0.5% are above 100. The most frequent values are 25, 26, 27, 24 and 23 (each about 2.6-2.8%).
- Per-sample: 113-162 distinct values, entropy 5.88-6.37 bits, mode share 2.5-3.4%.
- Deltas: +1 56.9%, +2 10.5%, +3 4.9%, with about 11-14% negative resets per sample.
- Aggregate SHA-256 of the samples concatenated in index order: `4bbd799291f4041fa0ae424b9fc6a015a62640d351988dc58d0918b1bf5cd5c2`
- Strict v2: STRONG. Best ratio 2.30 (`zl.delta_int`), gap -9.73%. Nearest family is `hf_grandtour_hesai_xt32_lidar_point_intensity_u8` at fdist 0.712 (d_bf 0.27, c_top3 0.27, not a clone). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/noaa_nefsc_bottom_trawl_svlen_fish_length_cm_u8`: PASS, no warnings.
- `bash staging/.../verify.sh` (run myself): `verify ok: samples=121 ({'FALL': 62, 'SPRING': 59}) values=3209436 median=24080 min=8782 max=50724`. verify.sh is an independent DictReader/Decimal re-derivation with its own sub-cm species detection. build.sh and verify.sh make no network calls, and a grep found no credentials anywhere in the scripts.
- Independent byte check: my own minimal `csv.reader` parse (drop the 5 excluded species, keep integral 1..255) matched the stored bytes exactly for FALL 196307, 197208 (Atlantic Twin), 201704 (Pisces) and 202504, and SPRING 198002, 202302 (smallest) and 202602 (Pisces).
- Unit check over the raw CSV (3,383,054 rows):
  - Per-species ranges are plausible cm for every major taxon: spiny dogfish median 70 (max 117), silver hake 24, longfin squid mantle 11, sea scallop 8 (max 21), rock crab 6, cod 51 (max 150).
  - A per-decade median scan flagged only 2 of 626 kept species (generic Cephalopoda and cutlassfish). Both reflect changing size composition, with no 10x unit shift.
  - `LENGTH_COMMENT` is blank in every row but one.
- Native duplicate keys: 2,346 rows. The examples are Majoidea (spider crab group code 317) rows repeated within a station. They are kept as published (0.07%).
- Near-duplicate scan: all 121 sha256 are distinct, and none of 50,088 64-value windows with 12 or more distinct values occurs in two different cruises.
- Rights: I fetched InPort 22560 and 22561 full-list myself and confirmed the distribution URLs, the Data Access Directive and waiver answers, the use constraints and the "non-representative tows upon request" sentence quoted above.
- Novelty:
  - A grep of `datasets/` for `nmfs_odp|PEMAD|SVDBS|SVLEN|inport/item/2256` found nothing.
  - `novelty.py --terms` matched only the two DATRAS recipes, on the generic words "trawl"/"datras".
  - `--type/--instrument/--archive` returned 0 families, and `--vocabulary` has no fish-length type.
  - The downstream term check found nothing.
  - `--url` crashed on a malformed URL in another recipe's script (an unrelated tooling bug), so I used the grep instead.
