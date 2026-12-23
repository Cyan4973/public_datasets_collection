# Etalab cadastre parcel contenance uint32 development

## Outcome

Accepted `etalab_cadastre_parcel_contenance_area_m2_u32`. Each value is the registered cadastral area (*contenance*) of one French land parcel, in whole square metres. The values come from the Etalab cadastre export of the DGFiP Plan Cadastral Informatisé, vintage 2026-09-01.

This is the corpus's first cadastral land-area family. The only other French land-register family is `etalab_geodvf_residential_built_surface_m2_u16`, which has a different source (DVF transactions), a different quantity (built floor area of conveyed dwellings) and a different width.

The candidate went through one documentation-only repair. The first draft described the native `parcelles.dbf` order as commune → section → numéro, with spatially adjacent neighbours, and misstated maxima, nulls and zeros. The samples were rebuilt byte-identical, and the documentation now states the measured order statistics.

## Source and rights

- Portal: <https://cadastre.data.gouv.fr/datasets/cadastre-etalab>
- Files: `/data/etalab-cadastre/2026-09-01/shp/departements/{dep}/cadastre-{dep}-parcelles-shp.zip`
- Licence: the data.gouv.fr dataset record `cadastre` (id `59b0020ec751df07d5f13bcf`, organization data.gouv.fr) declares `"license": "fr-lo"`, which is Licence Ouverte / Open Licence (Etalab). Its resources point to the cadastre.data.gouv.fr download portal.
- Upstream licence: the DGFiP source dataset "Plan Cadastral Informatisé" (Ministères économiques et financiers) is `lov2`, Licence Ouverte 2.0.
- Both licences allow reuse, including commercial reuse, with attribution. `download.sh` re-checks the licence id and the dataset identity on every run.
- Safety: the parcel layer carries identifiers, geometry, contenance and dates, with no owner information. Only contenance is emitted.

## Shape and conversion

Each natural record is one département's published parcel layer: the `parcelles.dbf` attribute table, stored as entry 0 at offset 0 of the département zip.

**Selection.** The 96 metropolitan codes (01–95 without 20, plus 2A and 2B) are sorted as strings and every second one is taken. The overseas départements 971–976 are excluded because Guyane is a different land-tenure regime, with parcels up to 9.9e8 m². `download.sh` re-derives the selection from the live vintage listing and fails if it differs from `sources.tsv`.

**Download.** For each département, `download.sh` first fetches the last 8 KB of the zip. It checks the zip size (Content-Range total) and the central-directory entry for `parcelles.dbf` (CRC32, compressed size, uncompressed size) against `sources.tsv`. It then range-fetches only the local header plus the DEFLATE member, using a manual resume loop. In total it fetches 546,264,845 bytes, out of 10.2 GB of full zips.

**Build.**
- The member is inflated in memory and its CRC32 and size are checked.
- The dBASE III header is parsed through its field descriptors. `contenance` must be N(12,0).
- Records flagged as deleted (`*`) are skipped. Blank or `.`-only fields are dropped and counted as nulls. Zero is kept as a real value. Any other text is fatal.
- Values are written as little-endian `uint32`, without scaling, in native record order.

**Record order.** The native order interleaves the département's communes. The fraction of consecutive records whose `commune` differs ranges from 0.471 (dept 92) to 0.885 (dept 38). Within each commune's own records, each (préfixe, section) is one contiguous run. Numéros are unsorted. The order is kept exactly as published, with no tiling.

## Accepted output

- Samples: 48 (one per département)
- DBF records: 46,078,912, of which 0 are deleted
- Nulls dropped: 16,800 (0.036%)
- Primary values: 46,062,112
- Primary bytes: 184,248,448
- Sample size: minimum 137,724 values (dept 90), median 970,017, maximum 1,862,172 (dept 24)
- Value range: 0 to 97,060,000 m². The maximum is in dept 07 and needs 27 bits.
- Values above 65,535: 521,215 (1.13%); per département from 0.10% (dept 92) to 3.6% (dept 52)
- Zeros: 5,590, present in 43 of 48 départements
- Multiples of 5 (the historical arpentage lattice): 47.9% overall; per département from 23.3% (dept 92) to 70.8% (dept 46). The README's "about 40–57 %" understates this spread.
- Strict v2: OK. best_bf 2.51, top op `zl.tokenize_numeric_sorted`, gap −1.58%. The nearest family is local `stb_puws_rail_waybill_freight_revenue_usd_u32` at fdist 0.195, d_bf 0.039 and c_top3 0.115, so it is not a clone. No redundant-series, sibling-clone, fill or interleave warnings.

## Judge checks

- `python3 tools/autocollect/gate.py staging/etalab_cadastre_parcel_contenance_area_m2_u32` passed with no warnings.
- My own `bash verify.sh` run passed (rc=0) in about 11.7 minutes. All 48 départements were re-derived and byte-compared, and the index fields and commune_change_rate were recomputed. The summary was values=46,062,112, bytes=184,248,448, above_u16=521,215, and `manifest_scope=ok`.
- I wrote an independent stdlib decoder (local zip header, raw inflate, DBF descriptors) and ran it on depts 92 and 90. Its values equal the stored arrays exactly. On the same two départements:
  - Ids are unique but not sorted.
  - Commune runs number 76,439 out of 162,332 records (dept 92) and 88,176 out of 137,793 (dept 90).
  - Sections are contiguous within each commune's subsequence in 36/36 and 101/101 communes.
  - In the global stream they are not contiguous: 77,009 runs for 1,234 (commune, section) keys in dept 92.
- I read all 48 samples with `struct` and checked:
  - medians, p99 values and maxima per département;
  - the share of values above u16;
  - the share of the most common value (0.79% at most);
  - the longest run of identical values (41);
  - the lag-1 autocorrelation of log values (0.09–0.28);
  - that all 48 sha256 values are distinct and match the index.
- No sentinel values: the largest values are 97,060,000, 58,744,128, 28,360,000 and 16,350,000 m², all plausible large forest, mountain or wetland parcels.
- Rights: I read the stored data.gouv.fr API JSON (license `fr-lo`) and probed the PCI dataset record (`lov2`) and the data.gouv.fr licence list (`fr-lo` = Licence Ouverte / Open Licence).
- Credentials: a grep for tokens, keys, passwords and authorization headers in the recipe found nothing.
- Novelty:
  - `novelty.py --terms` found no parcel-area family. Its matches are only incidental words.
  - `novelty.py --url` crashes on a malformed URL elsewhere in the corpus, so I grepped for the source host by hand; it appears only in this staging recipe and the ledger.
  - `novelty.py --type/--instrument/--archive` all returned 0.
  - No similar family exists in `transformer/source_data/le-u32`.
- Hygiene: `scripts/__pycache__` is covered by `.gitignore`.
