# JEFF-4.0 proton sub-library (stable targets): Kalbach-Mann emission spectra b0(E') and precompound fraction r(E'), float64

This recipe collects the **continuum energy-angle tables of light particles
emitted in proton-induced reactions**. It uses the JEFF-4.0 evaluated proton
sub-library for 288 stable targets (OECD NEA Data Bank). Each sample is one
target-nuclide evaluation file (`p_ZZ-Sy-AAAg.jeff`, one ENDF-6 MAT). From its
MF6/MT5 section, every Kalbach-Mann LIST record (LAW=1, LANG=2) holds tuples
`(E', b0, r[, a])`. These are de-interleaved into two homogeneous primary
series:

| series | quantity | unit | domain |
|---|---|---|---|
| `jeff40_proton_mf6_mt5_kalbach_b0_emission_spectrum_f64` | b0(E,E'): normalized emission energy-spectrum density of the outgoing particle | 1/eV | >= 0; 1.5% exact 0, the 1e-19 evaluator floor 10.8% overall (1.6-3% in light targets, up to 17% in heavy ones), typically 1e-12 … 1e-5 |
| `jeff40_proton_mf6_mt5_kalbach_precompound_fraction_r_f64` | r(E,E'): Kalbach precompound (pre-equilibrium) fraction | dimensionless | [0,1]; 21.3% exactly 1, 2.9% exactly 0 (realized) |

Both series come from the same tuples, so their samples correspond one-to-one
and have equal value counts. The values are little-endian IEEE-754 binary64,
in stored order: subsection (product), then incident proton energy E, then
outgoing energy E'.

## Source

- Record: <https://data.oecd-nea.org/records/h1k1t-vfy36>,
  DOI 10.82555/h1k1t-vfy36, "JEFF-4.0 Evaluated Data: proton data for stable
  targets", published 2025-06-18 by the Joint Evaluated Fission and Fusion
  Project. It is part of the JEFF-4.0 collection (10.82555/ffpny-dng95).
- File: `JEFF40-Evaluations-Proton-Stable.zip`, 199,066,952 bytes:
  - published md5 `4c71d97d1004f96175fede1db4a1cb46`
  - sha256 `70c0ec80555eb976889f8e0c642d4a80fc08e2be5bb65e7801d686d9e92fca86`,
    measured by the screener's earlier full fetch.
- 288 flat members, from `p_1-H-001g.jeff` to `p_92-U-238g.jeff`, about
  906 MB of uncompressed text. The sorted names were resolved from the
  portal's zip previewer
  (`https://data.oecd-nea.org/records/h1k1t-vfy36/preview/JEFF40-Evaluations-Proton-Stable.zip`)
  and are pinned in `scripts/expected_members.txt` (sha256 `0e2c6209…7fdc8`).
- Lineage, from the record description: the sub-library "relies on a thorough
  review comparing and selecting evaluations from TENDL-2023, JENDL-5 and
  ENDF/B-VIII.1 libraries", and PADF-2 activation data are merged in. The
  probed files (Ne…Cl, MF1 text: "SCK - KIT EVAL-FEB25") say: "TENDL-2023
  evaluation was taken as reference", with residual-product multiplicities in
  MF6/MT5 replaced by PADF-2. Each index row records the MF1 identification
  line and which of TENDL / JENDL / ENDF/B / PADF the description mentions.
  This lets a reviewer see the lineage mix per sample.
- The NEA content endpoint **ignores HTTP Range**: a ranged GET returns 200
  with the whole file. So `download.sh` cannot resume. Each attempt restarts
  into an empty `.part` file, with curl `--retry 10`, a
  `--speed-limit 1024 --speed-time 120` stall guard, and up to 6 outer
  attempts. Size, md5 and sha256 are then checked before the rename.

## What is emitted, and why the scope is restricted to LANG=2

MF6/MT5 of these files holds one subsection per reaction product (NK of 1 to
more than 100). Probes of 19 real members, taken from the first 6 MB of the
zip stream, showed:

- **LAW=1, LANG=2 (Kalbach-Mann), NA=1**: exactly the six light ejectiles n
  (ZAP 1), p (1001), d (1002), t (1003), 3He (2003) and alpha (2004). These
  are the subsections used.
- **LAW=1, LANG=1, NA=0**: the recoil energy spectra of the residual nuclei
  (dozens per file, short tables of 6-35 incident energies). Some appear
  twice, as LIP=0/LIP=1 ground/isomer copies with identical tables. The gamma
  spectrum (ZAP 0) is also LANG=1. These are **excluded**. Recoil spectra are
  a different physical regime (keV-scale E' grids and much larger densities),
  and the LIP copies would put exact duplicates inside a sample. The b0 unit
  is the same, but restricting to LANG=2 keeps series 1 one coherent quantity:
  light-particle emission spectra.
- **LAW=0** subsections (residual products added from PADF-2) have no
  distribution body.

The reader walks every LAW exactly. LAW 0/3/4 have no body. LAW 2/5 have a
TAB2 plus NE LIST records. LAW 6 has one CONT. LAW 7 has a TAB2, then per E a
TAB2 plus NMU TAB1s. Any other LAW is fatal, so the field offsets never drift
into the next subsection. Only these are emitted: tuple[1] (b0) and
tuple[2] (r) of each **continuum** tuple of a LANG=2 LIST. The first ND tuples
(discrete lines) are skipped and counted, though none were seen in the probes.
These are not emitted:

- the E' grid (a coordinate)
- yields and interpolation tables (helpers)
- the explicit Kalbach slope `a` (tuple[3] when NA=2; not present in the probes)
- LANG=1 coefficients.

## Selection (build.py, re-derived by verify.py)

Members are processed in sorted name order. The two series share tuples, so
each exclusion applies to both:

1. No MF6/MT5: excluded. `p_1-H-001g` has none.
2. Fewer than 1000 LANG=2 continuum tuples: excluded. In the probe this was
   `p_1-H-002g`, whose only subsection is a gamma line. In the full build, 28
   members have zero such tuples: they are the LAW=7 (non-TENDL) evaluations
   listed under "Realized build".
3. Fewer than 100 distinct values in either series: excluded.
4. A single value holding >= 80% of either series: excluded. This mirrors the
   gate's fill warning.
5. A b0 or r payload byte-identical to one already kept: excluded as a
   duplicate (for example, isotopes with an identical model setup).

Every exclusion and its reason is written to
`filtered/<id>/ingest_stats.json`. That file also lists the per-product tuple
totals and an informational **same-shape screen**: for each pair of kept
members with the same value count, the fraction of position-wise equal b0
values. In the probe, the only same-length pair (Ne-21 and Na-23) shared
0.08% of values.

## Conversion

`scripts/endf_mf6.py` is a pure standard-library ENDF-6 reader. Each
11-character field is parsed exactly. It handles:

- the exponent form without an `E` (`1.000000-19`, `3.068646+2`,
  `-1.2345-5`), with or without a leading sign
- a space inside the exponent
- explicit `E`/`e` and Fortran `D`
- plain decimals
- blank fields: ENDF reads blank as 0, and the reader counts them.

The normalized decimal text is converted once with Python `float()` to
binary64. There is no float32 step, interpolation or rescaling. In the probe,
the only float32-exact b0 values were the exact zeros, so the 7-digit decimals
need binary64. Index min/max are computed from the stored float64 values.

These structural checks are fatal in build and verify:

- `NW == NEP*(NA+2)`
- `1 <= NA <= 2` for LANG=2
- `0 <= ND <= NEP`
- E' non-decreasing inside each LIST continuum. This catches an offset slip
  that would mix E' into b0.
- `b0 >= 0` and `0 <= r <= 1`
- all NK subsections consumed exactly, with SEND immediately after.

## Validation

- `download.sh` checks:
  - the record JSON: id, title, publication date, rights == `[cc-by-4.0]`,
    the single file key, size and md5
  - the zip's size, md5 and sha256
  - the pinned 288-name member list
  - a decode of `p_13-Al-027g.jeff`, which must yield >= 1000 tuples and the
    six light-ejectile products.
- `build.sh` runs `scripts/selftest.py` first. The self-test runs both readers
  on synthetic ENDF files. They cover:
  - all the float forms above, signed zero and blank fields
  - LIST records that wrap across lines, with NW not a multiple of 6
  - ND>0 discrete tuples, and LANG=2 with NA=1 and NA=2
  - a LANG=1 subsection
  - LAW 0/2/4/5/6/7 bodies (LAW 7 nested)
  - an MF6/MT2 section placed before MT5
  - a free-form tape-ID line.

  It also checks rejection of a wrong NW, leftover lines, r > 1, decreasing
  E', negative b0 and an unsupported LAW.
- `verify.sh` independently re-derives every sample from the zip. It uses a
  separate position-based record reader and a regex float parser, and shares
  no code with the build. It then:
  - re-applies the selection
  - checks sample bytes and index fields (counts, min/max, zero/one/distinct
    counts, mode share, MAT, NK, sha256), plus the exclusion list, floors,
    the 1 GB cap and the manifest totals
  - rejects non-finite, constant, low-distinct or fill-dominated samples.

## Realized build (2026-12-24)

- 288 members considered, 257 kept for each series (514 samples). Each series
  has 3,034,878 values and 24,279,024 bytes; the median sample is 11,910
  values. Both series total 48,558,048 bytes.
- Product mix of the emitted tuples: n 589,479, p 591,082, d 474,672,
  t 442,747, 3He 401,513, alpha 535,385. Every kept sample has all six light
  ejectiles.
- b0: 1.49% exact zeros. The largest per-sample mode share is 0.170 (the 1e-19
  floor in heavy targets).
- r: 21.3% exactly 1.0 and 2.9% exactly 0. The largest per-sample mode share
  is 0.327 (Pb-208).
- 31 exclusions, the same for both series:
  - 3 with no MF6/MT5: H-1, He-3, He-4.
  - 28 with zero Kalbach tuples: H-2, Li-6/7, Be-9, C-12/13, N-14, O-16,
    Ti-49, Cu-63, Y-89, Rh-103, Pd-102/104/105/106/108/110, Ag-107/109,
    Ta-181, W-180/182/183/184/186, U-235/238. Apart from H-2 (a single LANG=1
    subsection), these are the non-TENDL evaluations. Their light ejectiles
    are LAW=7 laboratory angle-energy tables, not Kalbach-Mann, so they hold
    no b0/r of this kind. LAW=7 is walked and skipped.
  - The distinct-value, fill and duplicate rules excluded nothing.
- Lineage: the MF1 description of all 257 kept members cites TENDL. In
  effect, the realized series are the TENDL-2023 (TALYS) Kalbach tables as
  adopted into JEFF-4.0.
- Same-shape screen: 22 kept pairs have equal lengths. The highest
  position-wise b0 equality is 5.2% (Ba-136 and Pb-207), so there are no
  near-duplicate members.
- **Source anomaly kept as stored:** in `p_8-O-018g`, the 3-tuple LIST at
  E = 16 MeV of the LANG=2 subsection reads
  `(0, 1.460148e-6, 0) (6.848619e5, 1.396565e6, 0) (6.848619e5, 0, 0)`.
  The b0 of 1.396565e+6 /eV is about 11 orders of magnitude above every
  other b0 in the library (the next largest is 6.8e-4). This is an evaluator
  artifact, not a parser shift: the word counts, E' order and SEND
  consumption all check out. It is the sample's max and is kept, because the
  recipe copies values without editing them.
- Text decoding: some members contain non-ASCII bytes in MF1 comment text,
  so both readers decode the text as latin-1 (byte-transparent). Numeric and
  control fields are still parsed strictly, so a stray non-ASCII byte in a
  number is fatal.
- Strict v2 (`strict_v2.py gate` and `zlsim.py gate`) on the full output:
  verdict **STRONG**, with no redundant series, sibling clones, fill warnings
  or interleave warnings.
  - b0 is nearest to `cfpb_hmda2023_lar_closing_costs_f64` at fdist 0.222
    (d_bf 0.63). The nearest local family with similar compression is the
    fishtree branch lengths at fdist 0.344 (d_bf 0.088).
  - r is nearest to the Li phase-field order parameter at fdist 0.444. JEFF
    TSL S(a,b) is at 0.574.
  - The JEFF MF33 covariance family does not appear among the 10 nearest
    neighbors of either series.

## Authoring probes (2026-12-24)

- Record API: title "JEFF-4.0 Evaluated Data: proton data for stable
  targets", `rights` = `[cc-by-4.0]`, one file of 199,066,952 bytes with md5
  `4c71d97d…cb46`.
- The first 6 MB of the zip stream gave 19 complete members (H-1 … Cl-35).
  Of these, 17 qualify, with 9,620 to 11,830 tuples each (median 11,157). In
  total that is 185,705 values per series:
  - b0: 1.5% zeros and 1.6-3.1% at the 1e-19 floor per sample (that floor is
    the per-sample mode), no negatives, max up to 2.5e-4
  - r: 10.7% exactly 1.0 and 2.7% exactly 0. The per-sample mode share is at
    most 0.133.
- The scout's full-library count, which included all products, gave r = 3.03 M
  values over the library (median 11,834 per member). The expected realized
  output is therefore about 250-260 samples × 2 series, roughly 24 MB per
  series. The manifest `sample_count` / `total_size_bytes` are set from the
  realized build.
- Early Strict v2 (`zlsim.py gate`) on those 17 probe samples gave verdict
  **STRONG**, with no redundant series, no sibling clones and no fill
  warnings:
  - b0 is nearest to `nrel_resstock2021_state_enduse_load_profiles_f64` at
    fdist 0.217. d_bf 0.029 and c_top3 0.076 are both under their
    thresholds, but fdist (>= 0.15) and the gap (+6.75% vs -0.26%) keep it
    from being a clone.
  - r is nearest to the Li phase-field order parameter at fdist 0.428. The
    JEFF TSL family is at 0.62.

## Rights and attribution

The record's `metadata.rights` is exactly `cc-by-4.0` (Creative Commons
Attribution 4.0 International), and the zip is the record's only file. The
sibling JEFF-4.0 records already in the corpus (TSL `scmva-nqh68`, neutron
`e9ajn-a3p20`) carry the same rights. Cite:

> Joint Evaluated Fission and Fusion Project (2025). *JEFF-4.0 Evaluated Data:
> proton data for stable targets*. OECD Nuclear Energy Agency.
> https://doi.org/10.82555/h1k1t-vfy36

The underlying evaluations come from TENDL-2023 (TALYS-based), JENDL-5 and
ENDF/B-VIII.1, with PADF-2 activation data. They are redistributed by the NEA
under the record's license.
