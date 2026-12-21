# AlphaFold DB v6 long-protein pLDDT profiles (uint16 centi-pLDDT)

Per-residue pLDDT (predicted lDDT-Cα, 0-100) confidence profiles from the
AlphaFold Protein Structure Database v6, for every reviewed UniProtKB/Swiss-Prot
protein of 1,000-2,700 residues that has an AFDB v6 F1 model. Each sample is one
protein's complete profile, N- to C-terminus, stored as uint16 hundredths of a
pLDDT point (0..10000). One protein per file; nothing is concatenated.

## Source and licence

- Files: `https://alphafold.ebi.ac.uk/files/AF-<accession>-F1-confidence_v6.json`
  with keys `residueNumber`, `confidenceScore` and `confidenceCategory`. A
  non-default User-Agent is required (an empty agent gets HTTP 403). The recipe
  sends an honest identifying UA and needs no browser UA.
- Generator: all AFDB v6 UniProt entries come from the "AlphaFold Monomer v2.0
  pipeline" (`toolUsed` in the AFDB API; provider GDM; release 2025-09-15 on
  UniProt 2025_03). The `_v6` suffix in every URL pins the database version.
- Licence: CC BY 4.0. The live AFDB application bundle says "AlphaFold data are
  available under the Creative Commons Attribution 4.0 International license
  (CC BY 4.0), except AlphaFold Kinome data, which are available under
  ... CC BY-NC 4.0". At authoring time the bundle was `main-4KOEGYQV.js`,
  sha256 `47af18f1…543e`. The bundle filename changes on each deploy: the
  bundle pinned by the accepted PAE recipe now returns 404. So `download.sh`
  resolves the current bundle from the homepage and checks the licence phrases
  by content. Kinome, AlphaMissense (CC BY-NC-SA) and AlphaFold 3 data are not
  touched.

## Scope

`accessions.tsv` (committed) pins the population. `discover.sh` resolved it
through the UniProt REST stream endpoint, release 2026_04:
`reviewed:true AND length:[1000 TO 2700]`, sorted by accession. That gives
18,250 entries; dropping 139 fragment entries leaves 18,111 accessions from
2,700 taxa (human 2,193, mouse 1,940, *Arabidopsis* 804, rat 669, fly 538,
yeast 517, ...). The lower bound of 1,000 residues meets the repository's
1,000-value median floor. The upper bound of 2,700 is AFDB's single-model limit,
so every record is one full-length F1 model. Longer human proteins are tiled
into overlapping fragments, and those are excluded.

Not every accession has a v6 model, because UniProt moved on after 2025_03. In
a random probe of 40 accessions, 36 returned a document and 4 returned 404
(`NoSuchKey`; the API also returns 404 for them). All 36 matched the UniProt
length exactly. 404s are recorded in `absent.tsv` and skipped. Documents whose
residue count differs from the pinned UniProt length (sequence revised since
the model was built) are excluded and counted in `ingest_stats.json`. The
realized sample count is whatever survives.

Realized (download 2026-12-21, pinned in `pins.tsv`):

| | count |
|---|---|
| accessions listed | 18,111 |
| HTTP 404 (no AFDB v6 model) | 1,312 |
| documents present | 16,799 (328,931,833 bytes JSON) |
| excluded, residue count != pinned UniProt length | 60 |
| **samples** | **16,739** from 1,798 taxa |
| values / bytes | 23,190,303 / 46,380,606 |
| residues per sample | min 1,000, median 1,271, max 2,699 |

By organism: human 2,187, mouse 1,934, *Arabidopsis* 802, rat 653, fly 517,
yeast 517, *Dictyostelium* 509, *C. elegans* 402, and a long tail. Global
values range from 187 to 9,900 centi-pLDDT, with 2,810 distinct values and no
fp16-inconsistent values.

## Value lattice

Every published score has exactly two decimals, so `score*100` is an exact
integer. `build.sh` uses a float tolerance of 1e-6; `verify.sh` uses exact
`Decimal` arithmetic. The scores are also IEEE binary16 values rounded to 0.01:
spacing is 1/16 on [64,128), 1/32 on [32,64) and 1/64 on [16,32) and finer below 16 (the realized output has 93 distinct centi fractions in total). Most centi
values therefore end in .00/.06/.12/.19/.25/.31/.38/.44/.50/.56/.62/.69/.75/.81/.88/.94.
Across a 52k-value probe there were 64 distinct fractional parts, and 100% were
fp16-consistent. `ingest_stats.json` reports `fp16_inconsistent_values`. The
recipe keeps the published 0.01 lattice and does not re-express the values as
fp16. Ordered domains sit on plateaus around 85-98; disordered linkers and
termini fall to about 20-50.

## Pipeline

- `download.sh`: licence check, then the accessions still pending are fetched
  in batches of 200. Each batch is one curl process with connection reuse and
  sequential transfers, with a 1 s pause between batches. That is about 6
  requests/s. The host rate-limits with HTTP 429, which the retry passes
  absorb: the realized full run took about 3.6 h (12,940 s). Each 200 response is
  validated before it is stored:
  - exact key set
  - `residueNumber == 1..L`
  - equal array lengths
  - scores finite and within 0..100, on the 0.01 lattice
  - `confidenceCategory` consistent with the D<50≤L<70≤M<90≤H bands

  404 responses are recorded, and other failures are retried in up to 5
  passes. `finalize` re-validates the whole store and writes
  `realized_pins.tsv` (per-document bytes and SHA-256, plus the 404 set). It is
  committed as `pins.tsv` (sha256 `17a90963…8827`), and every later run must
  reproduce it exactly. Re-runs resume.
- `build.sh`: checks every document against the pins, re-validates it, keeps
  the length-matched ones, and writes
  `samples/<id>/alphafold_plddt_centi_u16/AF-<acc>-F1_plddt_centi.bin` as
  uint16 LE, plus `index/<id>/samples.jsonl` and the ingest stats.
- `verify.sh`: re-parses each source with `Decimal`, re-derives and
  byte-compares every sample, and re-checks index fields, min/max/sha256, the
  expected sample set, duplicates, constant samples, floors, value-alphabet
  size, and the manifest `sample_count`/`total_size_bytes`.

## Novelty

The nearest local family is `alphafold_db_pae_matrices_f32`: same host,
different file (`predicted_aligned_error`), a different quantity (pairwise
error in Å) and a different width. No pLDDT recipe, attempt or ledger row
exists. The screener's Strict v2 prescreen on 8 long human proteins found the
nearest feature distance at 0.477, above the 0.40 STRONG bar.
