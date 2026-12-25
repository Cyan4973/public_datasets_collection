# EXFOR-2026 measured reaction cross sections (barns, float64): development report

## Outcome

Accepted `iaea_exfor2026_measured_reaction_cross_section_barn_f64` from the IAEA/NRDC EXFOR Master File, version EXFOR-2026 (file dated 2026-12-24).

This is the first family in the corpus with **experimentally measured** nuclear reaction data. The nuclear-data families already accepted are evaluated or processed libraries:

- `openmc_fendl32_neutron_reaction_xs_f64`: NJOY-processed pointwise cross sections from FENDL-3.2.
- `nea_jeff40_*`: covariance, emission and thermal-scattering data from JEFF-4.0.
- `github_mit_wmp_endfb71_multipole_curvefit_f64`: multipole fit coefficients.
- `iaea_ripl4_bskg3_comb_spin_parity_level_density_f64`: model level densities.

EXFOR values are what experimenters reported: 2 to 6 significant decimal digits, counting scatter, and negative background-subtracted points.

## Source and rights

- Source: `https://nds.iaea.org/nrdc/exfor-master/exfor-2026/exfor-2026.zip`
  - 381,829,280 bytes, sha256 `aad8cc5fad8bb8f195d50c750339b9ea05aa11ed1ed1456707cda35556f30292`.
  - One deflate member, `exfor-2026.txt`: 2,392,072,236 bytes, CRC-32 1989928544, first record `LIB 2026 20261224`, last record `ENDLIB`.
- License: CC BY 4.0.
  - The master-file page and the version-page script `master.js` both say: "The EXFOR Master File is distributed under the terms of the CC BY 4.0 license."
  - Terms of use: indicate the version (EXFOR-2026) and cite N. Otuka et al., Nucl. Data Sheets 120 (2014) 272, doi:10.1016/j.nds.2014.07.065. The manifest citation does both, and the official BibTeX is pinned by sha256.
  - The "Agree" checkbox on the page is client-side only. The zip is a plain anonymous GET.
- No personal data is emitted: author names exist only in BIB text, which is not emitted.

## Shape and conversion

The natural record is one EXFOR data subentry: one measured dataset from one experiment and publication. A sample is the subentry's `DATA` column in stored row order. That is usually incident energy, sometimes descending time-of-flight (TOF) order.

A subentry is kept only if all of these hold:

- Exactly one REACTION, with no pointer, whose coded quantity is exactly `(<target>(<proj>,<proc>)<product>,,SIG)`. No branch, particle, modifier or data-type subfields, and no ratios.
- No SPSDD (superseded) or CURVE (digitized) status, in the subentry or in SUBENT 001.
- No `DATA` heading in COMMON.
- Exactly one `DATA` heading, with unit exactly `B`.
- At least 1,000 non-blank values.

Subentries in MB or MICRO-B are excluded, not converted.

Conversion:

- Each 11-character field is parsed with the EXFOR float rule (E or D exponent, or a bare signed exponent such as `1.234+5`).
- Each value goes through correctly rounded `float()` and is written as little-endian IEEE binary64.
- Blank fields are skipped (238 of them) and never zero-filled.
- Exact duplicate vectors would be dropped; none were found.

## Accepted output

- Entries parsed: 27,206. Subentries: 201,603. DATA sections: 172,628.
- Rejection counts:

| Reason | Subentries |
|---|---:|
| Quantity not a simple SIG | 119,765 |
| Unit not B | 27,412 |
| Reaction pointer | 10,181 |
| Fewer than 1,000 points | 9,469 |
| SPSDD or CURVE status | 4,591 |
| DATA heading count not 1 | 571 |

- Primary samples: **639** (from 335 entries, 238 distinct reaction codes).
- By area: 1 → 408, 2 → 218, 3 → 5, 4 → 8.
- By process: N,TOT 458; N,F 113; N,G 51; N,INL 9; N,A 4; N,ABS 2; N,EL 1; N,SCT 1.
- Primary values: **3,843,615**. Primary bytes: **30,748,920**.
- Values per sample: minimum 1,000, median 3,982, p90 12,165, maximum 49,709.
- Value range: -32,719 to 514,491 b. 2.27% negative, 0.14% zero, 1.85% exactly representable in float32.
- Aggregate SHA-256 of the samples in index order: `8928481a699353026cf6a5b6f31ed9af6413f2c6d4542ca14a15c9bd33e028ab`.
- Strict v2: verdict OK.
  - best_bf 3.20, top op `zl.tokenize_numeric_sorted`, gap_pct 11.39.
  - Nearest family: `binance_spot_1m_klines_2024_q1:taker_buy_base_volume`, fdist 0.280, d_bf 5.3%, c_top3 0.35. Not a clone.
  - No redundant-series, sibling-clone, fill or interleave warnings.

## Caveats

- All samples are neutron-induced, and 72% are neutron total cross sections. No charged-particle or photonuclear subentry meets both the barn-unit and the 1,000-point rules.
- EXFOR compiles some measurements more than once. Samples that are more than 50% shared with an earlier sample hold 15,587 values (0.41%):
  - 23621005/006/007 (Er total cross section) are identical except for their first value.
  - 20012002 and 20955024 share 96% of their values.
  - Some area-2 Pu subentries overlap partially.
  - 23601002/003 are a constant-ratio renormalization.
- The 382 MB download yields 30.7 MB of output. It is a single-archive source with no leaner pinned bulk route.

## Judge checks

- Ran `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- Ran `bash staging/<id>/verify.sh`: exit 0, about 27 s.
  - The independent parser (Decimal conversion, buffered subentries) re-derived all 639 samples byte for byte.
  - It asserted that all 27,206 entries were read.
  - It also checked index fields, stored-double min/max, non-degeneracy and the manifest totals.
- Confirmed from the download log that the zip sha256 matches the pin and that the full decompress and CRC-32 check passed. Confirmed that `build.sh` reads only the local zip.
- Inspected the bytes of all 639 samples with `struct`: value statistics, f32-exactness, monotonicity, distinct-value ratios and a decade histogram.
- Streamed the raw member and compared four subentries (10003002, 13767003, 21828003, 23292040) record by record with the stored doubles. All matched, including signed fields without an E and descending TOF order.
- Checked near-duplicates two ways: by comparing same-length vectors and by hashing 16-value windows across samples. Found the 0.41% overlap listed above.
- Read the license pages myself. The CC BY 4.0 paragraph sits outside the only HTML comment on the index page and is also in `master.js`. Found no credential patterns in any script.
- Novelty:
  - `novelty.py --terms exfor nrdc nds.iaea.org` matched no other recipe, registry row or downstream family.
  - `--url` crashes on an unrelated malformed corpus URL, so I grepped manifests by hand. The two nds.iaea.org hits, RIPL-4 and FENDL, come from different source files.
  - `--type/--instrument/--archive`: 0/0/0.
