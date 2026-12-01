# BRO geotechnical CPT cone resistance and sleeve friction float32 development

## Outcome

Accepted `bro_cpt_iso22476_cone_resistance_f32`: per-sounding float32 depth profiles of electric-cone tip resistance qc and sleeve friction fs (MPa) from the Dutch Key Register of the Subsurface (Basisregistratie Ondergrond, BRO). This is the first geotechnical in-situ penetration family in the corpus. The nearest existing material is the SnowMicroPen snow penetration force profiles (int16) and KGS well-log gamma-ray depth series (f32). Those have a different medium, instrument, unit and quantity. Novelty kind: new source and new quantity, not a new modality.

## Source and rights

- Source: BRO CPT public API v1, `https://publiek.broservices.nl/sr/cpt/v1/` (OpenAPI 3.1 at `openapi.json`), anonymous.
- Discovery: 12 half-month POST `/characteristics/searches` (registration 2024-01-01..2024-06-30, `cptStandard = ISO22476D1`, `qualityRegime = IMBRO`, NL bounding box), each under the 2,000-result cap. That gives 7,351 characteristics. Of these, 3,124 are registered, not under review, and have `finalDepth - predrilledDepth >= 20.0 m`.
- Pinned list: `sources.tsv`, 215,655 B, sha256 `e0e73c723923826722a2832043fcfcb0501d8445f5fc68f8ef799f6e7cf4b424`.
- Objects: one GET `/objects/{broId}` per sounding; 3,124 IMBRO XMLs, 933,340,247 B. Each object embeds a `dispatchTime`, so its sha256 is recorded afterwards in `download_manifest.tsv`, and validation is semantic.
- License: CC0 1.0. The data.overheid.nl CKAN record 82536 "BRO - Geotechnisch sondeeronderzoek (CPT) as-is" (publisher TNO, access PUBLIC) describes the full BRO CPT register and declares `license_id = http://creativecommons.org/publicdomain/zero/1.0/deed.nl`. The INSPIRE-harmonised CPT record is also CC0, and the parent BRO record is Public Domain Mark.

## Shape and conversion

One natural record is one CPT sounding (one BRO object). Each sounding yields at most one qc sample and one fs sample. qc and fs are never interleaved.

The measurements are in `cptcommon:conePenetrationTest/cptcommon:cptResult/cptcommon:values`, encoded as swe text (`.`, `,`, `;`). Each row has 25 fields in the cptcommon 1.1 `ParametersType` order. Index 3 is `coneResistance` and index 18 is `localFriction`. Each object's own `cptcommon:parameters` element must list the same 25 names in that order.

The `-999999` sentinel is dropped per column only. Each decimal token is rounded once to IEEE-754 binary32 and written little-endian in source row order.

The qc profiles are split by contractor reporting lattice, classified per sounding by majority rule: 0.001 MPa or 0.01 MPa. Exclusions are counted in `build_stats.json`:
- 10 soundings with qc on a 0.1 MPa lattice
- 13 without fs (`localFriction = nee`)
- 10 with fs on a 0.1 MPa lattice
- 9 double registrations (token-identical qc and fs under a second broId; the later broId is dropped)

## Accepted output

| series | samples | values | bytes | median | min | max |
|---|---|---|---|---|---|---|
| `cpt_cone_resistance_qc_res0001mpa_f32` | 2,167 | 3,576,732 | 14,306,928 | 1,500 | 869 | 4,001 |
| `cpt_cone_resistance_qc_res001mpa_f32` | 938 | 1,552,433 | 6,209,732 | 1,472 | 822 | 4,089 |
| `cpt_local_friction_fs_res0001mpa_f32` | 3,092 | 5,096,080 | 20,384,320 | 1,495 | 823 | 4,080 |

- Distinct soundings: 3,115
- Primary samples: 6,197
- Primary values: 10,225,245
- Primary bytes: 40,900,980
- Median sample: 1,495 values

Value ranges:
- qc (0.001 series): p50 8.96, p99 49.1, max 109.52 MPa
- qc (0.01 series): p50 10.41, p99 48.4, max 94.0 MPa
- fs: p50 0.073, p99 0.566, max 1.836 MPa

A few hundred to a few thousand values per series are slightly negative (zero-offset drift in soft layers). They are kept as delivered.

Known minor imperfections:
- Two soundings (CPT000000234716 and 234717) report qc on a 0.005 MPa lattice and fall one in each qc series.
- One sounding (CPT000000231517) starts with nine −1.0 padding values.
- The README caveat still says "about 36 MB" of output; the realized total is 40.9 MB.
- The manifest's "roughly 0-60 MPa" describes the bulk of qc, not its 109.5 MPa maximum.

## Judge checks

- `gate.py staging/bro_cpt_iso22476_cone_resistance_f32`: PASS, no warnings.
- `verify.sh` re-run by the judge: VERIFY OK. It independently string-parses all 3,124 XMLs, compares every sample byte for byte, and checks the index, sha256, min/max, stray files, manifest counts, floors and the absence of byte-identical samples.
- Download log: fetched 3,124, failed 0, validated invalid 0. The sources.tsv hash matches the manifest. `build.sh` reads local files only. No credentials in any script.
- Bytes (stdlib `struct`, all samples):
  - Every value in 30 random samples per series is an exact 3-decimal value.
  - On-lattice share per sample: median 10% multiples of 0.01 in the fine qc series, against 96.8% in the coarse one.
  - Values above 80 MPa (47 samples) are continuous ramps, not clipping.
  - The largest mode share is 12% (delivered zeros in one sounding).
  - A 32-value window search finds no residual near-duplicates beyond pairs sharing about 100 values.
- Column identity: column 24 (frictionRatio) matches 100·fs/qc on 74–98% of rows in 8 random XMLs. Modal step is 2 cm in 35 of 42 sampled soundings and 1 cm in 7.
- Rights: the judge fetched the CKAN `package_search?q=sondeeronderzoek` response and confirmed the CC0 `license_id` on the CPT as-is and INSPIRE records, and Public Domain Mark on the parent BRO record. The API's OpenAPI info carries no conflicting terms.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries match nothing except this candidate's own staging and ledger rows. Measured zlsim breadth is OK, with nearest distances 0.079 (qc fine), 0.105 (qc coarse) and 0.072 (fs).
- The ≥20 m penetration cut is a declared pre-download catalogue filter on whole natural records, with no concatenation. It matches accepted precedents that selected natural records clearing the 1,000-value floor (hprc_bionano CMaps with ≥1,000 labels, NICER observations with ≥1,000 events).
