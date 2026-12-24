# OpenTopography Eaton post-fire Zenmuse L2 UAV lidar X int32 development

## Outcome

Accepted `opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32`: native LAS int32 X record codes of small-UAV lidar points. The platform is a DJI Matrice 350 RTK carrying a DJI Zenmuse L2, processed in DJI Terra with PPK. The surveys cover the debris basins along the San Gabriel Mountains front after the January 2025 Eaton Fire.

Comparable families already exist. Crewed Geiger-mode ALS X (`usgs_3dep_nc_geiger_laz_x_i32`) and the sUAS photogrammetric SfM X from another OpenTopography collection (`opentopography_ca21_bunds_sfm_metashape_laz_x_i32`) are both LAS X codes at 32 bits. This recipe adds a new sensor and platform regime in a known modality, so it is labelled `new_content_same_modality`. Its stored order is a wide-FOV UAV scanner sweeping a swath, sub-millisecond windows shuffled locally. Strict v2 measures it as distinct from every wired family.

## Source and rights

- Source: OpenTopography Community DataSpace OTDS.092026.6340.1, doi:10.5069/G9M043MB.
  - Citation: Haireti, Chen, Geyman and Lamb (2026), Caltech GPS.
  - Hosting: anonymous public MinIO bucket `dataspace` at opentopography.s3.sdsc.edu.
- Listing (2026-12-24): 116 `.laz` keys, which collapse by basename to 97 unique surveys (After/Before folder copies).
  - 89 surveys are kept: the uniform LAS 1.3 / PDRF 3 / scale 0.0001 / compressor 2 / 50k-chunk group.
  - 8 LAS 1.2 DJI Terra exports are excluded by header (`excluded.tsv`): a return-major order variant at about 9 B/point.
- License: CC BY 4.0.
  - The DataCite record gives `rightsIdentifier` `cc-by-4.0` with the legalcode URI.
  - The landing page shows "Use License : CC BY 4.0" and schema.org `"license" : "CC-BY-4.0"`.
  - `download.sh` re-fetches the DataCite record and checks it semantically.
- No server digest exists (MinIO ETags are placeholders). `download.sh` therefore checks:
  - pinned header-block and chunk-table SHA-256 values;
  - the header facts and the 10 leading chunk sizes;
  - the span of the decoded chunk table.

  It records each whole-prefix SHA-256.

## Shape and conversion

- Natural record: one basin-date survey LAZ file (85.5 MB-1.09 GB, 5,512,678-66,225,095 points).
- Bounded prefix: the unique set totals about 34 GB, so each sample is the chunk-aligned leading 10 LASzip chunks (500,000 points).
  - This follows the accepted MOSAiC TLS first-N-records precedent.
  - The prefix end is exact: the chunk table is fetched by a tail range GET and decoded.
- Decode: the repository's `tools/laz/laszip.py` `decode_pointwise_chunk`.
  - Each chunk must consume exactly its chunk-table byte length and yield 50,000 points.
  - Decoded X/Y/Z must lie inside the header bounds.
- Record bytes 0-3 (LAS X, signed int32 LE) are copied unchanged in stored DJI Terra export order.
  - No scale, offset, sort or filtering is applied.
  - `x_scale` (0.0001) and the per-file `x_offset` (49 distinct values) are kept in `samples.jsonl` as metadata.
- Y, Z and the other fields are not emitted.

## Accepted output

- Primary samples: 89, each 500,000 int32 values (2,000,000 B).
- Primary values: 44,500,000.
- Primary bytes: 178,000,000.
- Download: 659,663,767 prefix bytes + 73,501 chunk-table bytes.
- Coverage: 21 basin names over 8 dates (2025-10-31..2026-02-27).
  - 71 WhiteboxTools 'EXTRACTION' clips and 18 'LASzip DLL 3.4' files, with matching order statistics.
- Codes: -9,003,760..8,703,765.
  - Per-sample span: 441,551-3,274,907 codes (median 910,144).
  - 30 samples are entirely negative and 14 cross zero.
  - 135,278-447,390 distinct codes per sample.
  - Largest single-code share: 9.6e-5.
- Strict v2: OK.
  - Own best_bf 1.678 (`zl.range_pack`), production gap -5.98 %.
  - Nearest family: local DVSA odometer u32 (fdist 0.302, d_bf 0.046, c_top3 0.140).
  - No redundant-series, sibling-clone, fill or interleave warnings.
  - The Geiger and CA21 SfM LAS X families are not among the 10 nearest (fdist > 0.363).

## Judge checks

- `gate.py staging/<id>`: PASS, no warnings (values 44,500,000; bytes 178,000,000; 89 samples; median 500,000).
- `verify.sh`, re-run by the judge: exit 0 in 43 s, 89/89 byte-equal.
  - It decodes independently through a sparse-file rebuild with `read_header`, `read_chunk_table` and `iter_chunks`.
  - It also checks header X bounds, index sha256/min/max and manifest totals.
- `build.sh` and its Python modules read only `.data/downloads/<id>/`, with no network calls.
- Bytes, checked with stdlib `array`/`struct`:
  - Index sha256/min/max recompute on the stored int32, and all 89 sha256 values are unique.
  - Byte planes b0/b1 are about 8 bits, b2 2.5-5.3 bits, b3 is sign only: native LAS width, not widened.
  - Median |dX| is 3-45 m, with lag-1 delta autocorrelation about -0.50 and lag-2 about 0 in every inspected sample. That is scan noise around a moving swath centre, not a multi-component interleave.
  - 0 identical leading sequences across samples. The largest shared-value overlap (about 7%) is between same-basin repeat surveys that share an offset.
- Field identity: the judge decoded chunk 0 of `20251113_Rubio.laz` with `tools/laz/laszip.py`. The X field matched the first 50,000 sample values exactly. Those points sit at scan angles of -32 to -35 deg, return 1, with GPS times within 1 ms.
- Rights: the judge fetched the DataCite JSON (cc-by-4.0) and the landing page (CC BY 4.0, schema.org CC-BY-4.0). The scripts contain no credentials and there is no personal data.
- Novelty:
  - `novelty.py --terms` and `--type/--instrument/--archive` give no prior use of this source; the only match is this candidate.
  - `novelty.py --url` crashes on every URL with "Invalid IPv6 URL" (a tool bug), so the URL check was done by grepping manifests, the registry and the ledger: no hits.
  - Labelled `new_content_same_modality` rather than the manifest's `new_source`, because LAS int32 X codes already exist at 32 bits. This is a descriptive label, not a repair item.
