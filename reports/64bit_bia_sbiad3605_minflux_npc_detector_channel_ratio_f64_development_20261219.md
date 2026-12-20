# S-BIAD3605 MINFLUX NPC final-iteration detector channel ratio float64 development

## Outcome

Accepted `bia_sbiad3605_minflux_npc_detector_channel_ratio_f64`, built from all 44 raw
Abberior Imspector MAT v5 exports of BioImage Archive study S-BIAD3605.

This family is distinct from the accepted `bia_sbiad608_minflux_kinesin_localization_xy_f64`.
That recipe keeps final-iteration lateral position estimates in metres from a different
study (2-D live-cell kinesin tracking, CC0). This recipe keeps a different instrument
quantity: the per-localization detector channel ratio `itr.dcr`. That ratio is the fraction
of the final MINFLUX iteration's photons recorded on avalanche photodiode channel 1
(650–685 nm) out of the two-APD total (channel 2: 685–760 nm). Positions (`loc`, `lnc`,
`ext`) are deliberately excluded.

## Source and rights

- Study: Zhang et al., *Hydrophobic interactions of FG-nucleoporins are required for
  dilating nuclear membrane pores into selective transport channels after mitosis*
  (bioRxiv 10.1101/2025.09.08.674396). BioImage Archive S-BIAD3605, DOI 10.6019/S-BIAD3605,
  released 2026-06-14.
- Instrument: Abberior MINFLUX with a 100x/1.4 oil objective, 642 nm CW excitation and two
  SPCM-AQRH-13 APDs. 3-D DNA-PAINT (Imager2-Atto655 on anti-Elys nanobody) of nuclear pore
  complexes in fixed HeLa Kyoto cells.
- License: CC BY 4.0. The study-level attribute `License: CC BY 4.0` links
  `https://creativecommons.org/licenses/by/4.0/legalcode`, both in `S-BIAD3605.json` and
  in the live BioStudies API. It covers the deposited files, including
  `Files/MINFLUX/<treatment>/raw/*.mat`. `download.sh` re-checks the license, accession,
  DOI, MINFLUX instrument and two-APD text on every run.
- No personal data: the specimen is a cultured cell line.

## Shape and conversion

- Natural record: one raw MINFLUX acquisition export (`*_3D_FLUX_nn.mat`), giving one
  sample of the final-iteration `dcr` for every instrument-valid localization, in file order.
- Each export is an uncompressed MAT v5 file whose first element is the 1x1 struct `itr`.
  It has 21 fields in a pinned order and class, each N x K (x3), followed by eight 1 x N
  top-level variables (`sqi gri tim tid vld act dos sky`). Arrays are column-major, so
  `dcr[:, K-1]` is one contiguous N*8-byte block.
- `discover.sh` pinned per file: size, ETag, N, K, the 29 structural header fragments
  with their SHA-256, and the final-column `itr` and `dcr` offsets plus the `vld` offset.
  `download.sh` range-fetches only those parts (about 57.1 MB of the 9.08 GB). It
  validates HTTP 206, the exact Content-Range with the pinned total, the ETag and the
  length, then checks that the final column has itr == 9 throughout, that vld is in
  {0, 1}, and that every valid dcr is finite and in [0, 1].
- The values are copied bit-exactly. There is no rescaling, rounding or local
  re-derivation from counts. The schema refuses `miCOMPRESSED` elements, reordered fields,
  type demotion and any K outside {10, 11}. In K = 11 exports the leading column is an
  itr = -1 placeholder.
- The `vld == 1` filter is applied identically in build and verify. It removed nothing,
  since every localization had vld == 1.
- Excluded: earlier iterations, the positions, `cfr` (a constant at the final
  iteration), `efo`/`efc` (about 90% are float32-exact multiples of 500 Hz),
  `eco`/`ecc`, `tic`/`tim`, the other diagnostics, and the processed CSVs.

## Accepted output

- Source exports: 44 (DMSO 8, dTAG 15, Ctrl 10, RanT24N 11; K = 10 for 23 files,
  K = 11 for 21)
- Primary samples: 44 (none dropped)
- Primary values: 4,381,698
- Primary bytes: 35,053,584
- Minimum sample: 5,427 values
- Median sample: 78,348 values (upper median; 78,294.5 by the gate's definition)
- Maximum sample: 378,304 values
- Fetched bytes: 57,106,717 (whole files total 9,078,494,320)
- Aggregate SHA-256 of the samples concatenated in index order:
  `f8660d9189916f3a960798891bd8162d55cf0cf5bd40268228a9890ab93cec99`
- Strict v2 (driver): OK. Nearest family `pubchem_cid_monoisotopic_mass_f64`
  (fdist 0.192, d_bf 0.41, not a clone); best_bf 5.21; transformer gap 0.22%.

## Judge checks

- `gate.py` passed with no warnings. My own `verify.sh` run printed `verify_ok
  samples=44 values=4381698 bytes=35053584` and exited 0. The verifier is independent:
  it does not import the build's MAT walker or schema code, re-derives the offsets with
  its own tag reader, checks that the element chain reaches the file size, and
  byte-compares every sample.
- `build.sh` and `verify.sh` read only local `.data/` files. Network I/O (curl) is
  confined to `discover.sh` and `download.sh`, and no script contains credentials. The
  download log shows 44/44 `bulk_ok`.
- Bytes, decoded with `struct` over all 44 samples:
  - every value is finite and in [0.214, 0.946], and every sampled value is an exact
    rational p/q at float64 precision (median reduced denominator 68 for CBB681 files,
    98 for CBB1289)
  - 22,172 distinct values in total, 1,418–11,181 per sample
  - per-sample mode share 1.0–2.1% (1/2 or 3/5)
  - 3.76% float32-exact, so this is genuine double data, not widened f32 or integer
  - single scalar component, low lag-1 equality (about 0.2%)
  - all 44 payload digests distinct, and the FLUX_01/FLUX_02 pairs are different
    acquisitions
- Homogeneity: one quantity, unit, lattice, instrument, protocol and schema. The two
  campaigns differ only in photon budget and in a small mean shift (0.550–0.604, one
  dTAG file at 0.664), all well within one regime.
- Rights: I confirmed CC BY 4.0 in both the downloaded study JSON and the live API.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` show no prior
  S-BIAD3605 material, no dcr or photon-ratio family locally or downstream, and only
  the S-BIAD608 position recipe for MINFLUX. `novelty.py --url` crashed on an
  unrelated malformed URL in another recipe (a tooling bug), so I checked the URL with
  a manual grep, which matched only the card and the ledger.
- Minor wording, not blocking: the README says the ratios come from photon counts "of a
  few hundred". The measured reduced denominators suggest totals nearer about 100.
