# NCBI CDD NCBI-curated domain PSSM int16 development

## Outcome

Accepted `ncbi_cdd_ncbi_curated_domain_pssm_scores_i16` from the official NCBI
Conserved Domain Database v3.22 distribution.

This is the first CDD material in the corpus. It shares the protein-domain
profile-score modality with `pfam_profile_hmm_match_emissions_f32`, but it is
a different source, generation process and quantity:

- Pfam: HMMER3 match-emission costs, stored as 32-bit floats.
- This recipe: NCBI-built PSI-BLAST/RPS-BLAST PSSMs, made of integer scaled
  log-odds substitution scores on the BLAST Int2 score lattice. Six of the 28
  alphabet slots hold BLAST's native "cannot score" sentinel.

## Source and rights

- Source: `https://ftp.ncbi.nlm.nih.gov/pub/mmdb/cdd/little_endian/Cdd_NCBI_LE.tar.gz`
  - Size: 567,444,864 B
  - Last-Modified: 2026-10-27 17:10:24 GMT
  - Database title: CDD_NCBI.v3.22
- SHA-256 (NCBI publishes none; pinned from the first download):
  `51cbd142c320e29787d63ec782b9286ac6d9e69b6ecb3129d24e55e782153f1d`
- Cross-checks:
  - `cddid.tbl.gz` (8,921,546 B, SHA-256 pinned): PSSM-Id, accession and length per model.
  - `cdd.info`: content-checked for "cdd version 3.22" and "21403 models curated by NCBI/CDD".
- Scope: the CDD README defines scope C as "NCBI-curated CD models (subset 1)".
  It says `Cdd_NCBI_LE.tar.gz` "contains only NCBI-curated CD models". The
  externally sourced Pfam, SMART, COG, KOG, PRK and TIGRFAM sets and the 5.6 GB
  `cdd.tar.gz` are not fetched.
- License: US-government work, public domain. NCBI policy says: "Information
  that is created by or for the US government on this site is within the
  public domain." and "NCBI itself places no restrictions on the use or
  distribution of the data contained therein." NLM requests acknowledgment.
  Cite Wang et al., NAR 2023, 51(D1):D384-D388.

## Shape and conversion

- **Natural record:** one domain model's complete PSSM, `model_length × 28`
  ncbistdaa letters (`-ABCDEFGHIKLMNPQRSTVWXYZU*OJ`). It is kept in stored
  position-major order and written as one `<accession>.i16le` per model.
- **Source layout:** the `.rps` file holds Int4 LE columns, sliced by the
  header start_offsets.
- **Delimiter column:** each profile carries one extra trailing column filled
  with -32767, which is RPS-BLAST's inter-profile separator. It is dropped, and
  its presence is asserted for every profile.
- **Consistency:** for every profile, `columns-1` equals the `.aux` length,
  the `.pin` length and the `cddid` length. The PSSM-Id from the `.phr`
  defline equals the `cddid` value. Accessions are unique.
- **Width:** the Int4 container is narrowed to int16 losslessly. Every value
  is range-checked, and any out-of-range value aborts the build. The scores
  live on BLAST's Int2 lattice (`BLAST_SCORE_MIN = INT2_MIN`), so a 32-bit
  copy would be hollow.
- **Sentinels:** the -32768 sentinels are native PSSM content and are kept.
  - Slot `-` is always the sentinel.
  - Slots B, Z, U, O and J are the sentinel in 3,928,071 of 3,935,413 columns.
  - The remaining columns belong to 48 cd models that store finite scores in
    those slots, on the same ×100 scale. This is kept as stored and documented.
  - X carries a per-model value near -100 and `*` a per-model value near -400.

## Accepted output

- Volumes: 9 (`Cdd_NCBI.00`–`08`; 2,378 profiles each, 2,379 in volume 01)
- Primary samples: 21,403 (21,372 `cd` + 31 `sd`; 0 missing from `cddid.tbl`)
- Columns: 3,935,413
- Primary values: 110,191,564
- Primary bytes: 220,383,128
- Sample size: minimum 616 values, median 3,976, maximum 52,136
- Global range: -32768..+1348
- Sentinel count: 23,575,768 (share 21.40%)
- Aggregate SHA-256 of the per-sample SHA-256s:
  `c4626d5c29d4347e655f06e0da139ff47840d8ddd457d06852e6956e5c3fe437`
- Strict v2: OK
  - best_bf 1.9385, top op `zl.field_lz`, gap_pct -1.64
  - Nearest family: `omie_mic_continuous_intraday_trade_price_centi_i16`, fdist 0.341
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Known limitations

- NCBI keeps only the current CDD release on the FTP site; no archive of old
  binary releases is visible. When v3.23 is published, `download.sh` will fail
  on the Last-Modified, size or SHA pin. That is intentional: the recipe should
  then be re-pinned, not silently drift.
- 566 models built from very few sequences have more than 90% repeated
  columns. Across all models, within-model column repetition has a median of
  8% and a mean of 21%. This is native CDD content.
- One byte-identical pair: cd09698 and cd09745.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** ran `verify.sh` myself (exit 0, about 20 s). It re-hashed 36
  archive members and re-decoded 21,403 profiles through the independent
  `struct.iter_unpack` path, with a byte-for-byte match.
- **Local-only build:** confirmed `build.sh`, `verify.sh` and `cdd_rps.py`
  make no network calls and contain no credentials.
- **Bytes:** inspected with stdlib `struct` from `/tmp/autocollect/<id>/`.
  - Six random models, three columns each: realistic PSSM columns.
  - Per-slot distributions over 500 models: standard residues span about
    ±1340 with 1.5k to 2.3k distinct values per slot; X has 9 values and `*`
    has 29.
  - Duplication: one identical pair; 0.54% of columns are shared across models.
  - The 48 variant models match the ×100 scale (standard-residue score std
    221 vs 281).
  - The value -32767 never appears inside kept columns.
- **Rights and scope:** fetched the NCBI policies page and the CDD FTP README;
  both confirm the public-domain wording and that the archive holds only
  NCBI-curated models.
- **Novelty:** `novelty.py --terms` and the `--type/--instrument/--archive`
  queries found only `pfam_profile_hmm_match_emissions_f32` (32-bit) in the
  same measurement type, and no CDD, mmdb or PSSM source anywhere. The
  `novelty.py --url` mode crashed on an unrelated corpus URL ("Invalid IPv6
  URL"), so I grepped manifests, registry and ledger by hand for `mmdb/cdd`,
  `Cdd_NCBI`, `rpsblast` and `cddid`: nothing outside this candidate.
- **Precedent:** compared with the accepted Pfam recipe, which uses the same
  position × residue row-major matrix convention.
