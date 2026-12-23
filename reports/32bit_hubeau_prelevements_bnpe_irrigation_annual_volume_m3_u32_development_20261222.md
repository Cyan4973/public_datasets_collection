# Hub'Eau BNPE irrigation annual abstraction volume uint32 development

## Outcome

Accepted `hubeau_prelevements_bnpe_irrigation_annual_volume_m3_u32`. The source is the French national water-abstraction register (BNPE, *Banque Nationale des Prélèvements quantitatifs en Eau*) as republished by the Hub'Eau "Prélèvements en eau" API.

The family records the annual measured water volume withdrawn by each irrigation abstraction structure (*ouvrage*), in integer m³. One sample is the national cross-section for one abstraction year, 2008–2024.

The material is new to the corpus. No local or downstream family carries water-abstraction volumes. The only other Hub'Eau recipe, `hubeau_hydrometrie_qmnj_daily_mean_discharge_ls_u32`, holds river discharge from a different dataset and producer (Schapi).

## Source and rights

- API: `https://hubeau.eaufrance.fr/api/v1/prelevements/chroniques` (api_version 1.1.0), with the server-side filter `code_usage=IRR`.
- Paging: `size=5000` with a `fields=` projection. The projection leaves out structure names, communes and coordinates.
- Retrieval: 2026-12-22/23. The retrieval manifest was written at 2026-12-23T05:54:39Z.
- Volume: 174 pages, 194,274,810 bytes of JSON, 834,379 rows.
- Count pinning: per-year counts are pinned in `download.sh`. Drift is fatal unless `ALLOW_COUNT_DRIFT=1`.
- Page integrity: each page's bytes and SHA-256 are recorded in `retrieval_manifest.json`, and the build refuses any page that differs.
- Licence: Etalab Licence Ouverte 2.0. The Hub'Eau conditions générales say: "La réutilisation des Jeux de données est régie par la licence ouverte Etalab ... librement et gratuitement utilisables et réutilisables, y compris dans un but commercial". Attribution is required.
- Licence check: `download.sh` refetches the conditions page on every run and fails if the grant text is missing. It also checks the API page for the BNPE/redevance provenance text.
- Provenance: the volumes come from the water agencies' and offices' abstraction-charge (*redevance*) management. Volumes below 10,000 m³ are not declared for the charge, so the low tail is censored, as documented on the API page.

## Shape and conversion

Natural record: one abstraction year, meaning every retained IRR structure volume the register publishes for that year. Each structure has at most 17 annual values, far below the floor, so the year is the natural boundary.

Retention policy:
- `code_statut_instruction=REA` (realised abstractions only).
- Non-null volume.
- `code_mode_obtention_volume` in {MED "Mesure directe", MES "Volume mesuré"}. The code meanings were confirmed in the API swagger.
- Not flagged incorrect.

Dropped and counted, per year, in `ingest_stats.json`:

| Reason | Rows |
|---|---|
| EST (estimated) | 15,521 |
| FOR (flat-rate) | 46,686 |
| MEI (indirect measurement) | 2,271 |
| Negative volume (2008, AELB, −79,300 m³) | 1 |
| Identical status-variant duplicate (2011, AESN) | 1 |

No EVA, null, non-REA or flagged-incorrect rows occur.

Conversion:
- Volumes arrive as JSON floats. Each kept volume must be an exact integer in [0, 2^32−1]; no fractional volume occurs anywhere in the download.
- Values are stored unchanged as little-endian uint32.
- Order within a year is (code_ouvrage, mode, volume).
- The numeric part of `code_ouvrage` is emitted as an aligned auxiliary series. It does not count toward acceptance.

Producer coverage changes over time. 2008–2011 hold only AEAG, AELB, AESN and AEAP. AERMC, AERM and the overseas offices join from 2012. This is documented in the README and manifest. The quantity, unit and measured-mode process are unchanged, and the bulk distribution is stable across 2012.

## Accepted output

- Primary samples: 17 (one per year, 2008–2024)
- Primary values: 769,899
- Primary bytes: 3,079,596
- Smallest sample: 41,043 values (2010)
- Median sample: 45,492 values (2017)
- Largest sample: 49,011 values (2012)
- Distinct values overall: 123,059; per year 16k–31k
- Values above 65,535: 97,386 (12.6%); per year 7–19%
- Yearly maximum: 3.7M–5.2M m³ (2008–2011), 22M–41M m³ (2012–2024)
- Top value (0): 3.2–10.0% of each sample
- Auxiliary series: 17 samples, 3,079,596 bytes
- Primary aggregate SHA-256: `28ec9137be0f2d42b6856323407defdaecf42542c6e172120a6f520bd8b91abe`
- Strict v2: OK. Nearest family `fdic_sod_branch_deposits_kusd_u32` at fdist 0.2257, d_bf 6.6%, c_top3 6.6%. Best bf 1.94 (`zl.sparse_num`), gap_pct −1.88. No redundant, sibling, fill or interleave flags.

## Judge checks

- `python3 tools/autocollect/gate.py`: PASS, no warnings.
- `bash verify.sh`, run by the judge: passed. It re-derived all 17 years from the raw pages by glob and matched both series byte for byte, along with the index and manifest totals.
- Bytes: decoded every primary file with `struct '<I'`.
  - Per-year quantiles, lattice share (40–72% multiples of 10) and zero share are plausible for metered annual m³.
  - About 92% of structures recur in consecutive years, but only 3–8% of their values are identical, so the samples are not near-duplicates.
  - The top byte is used by a few values per year and the third byte by 12.6% of values, so the width is honest.
- Raw pages: profiled every year by agency and mode.
  - Kept rows are only MED/MES in every agency-year.
  - Every multi-row structure pairs a measured row with a FOR/EST row, so 0 structure-years keep two rows.
  - All volumes are floats with integral values; there is one negative row.
- Mode semantics: confirmed from the Hub'Eau swagger: MED = Mesure directe, MES = Volume mesuré, MEI = Mesure indirecte.
- Rights: read the locally fetched conditions générales and API page myself. No credentials in any script. Personal fields are excluded by the projection.
- Novelty:
  - `novelty.py --terms`, `--type`, `--instrument`, `--archive` and `--vocabulary` found no water-abstraction material. The only Hub'Eau hit is hydrometrie discharge.
  - `novelty.py --url` crashes with "Invalid IPv6 URL" on a corpus URL (a tool bug). A manual grep of `datasets/`, `attempts/`, `pipeline/` and `reports/` for `prelevement` found nothing outside this candidate.
- Volume: the recipe takes the whole IRR population of the register. Its size is comparable to accepted annual administrative families (`eia923_generation_fuel_monthly_total_mmbtu_u32`: 15 samples, 5.4 MB; `usbr_rise_daily_reservoir_storage_af_u32`: 7 samples, 0.8 MB).
