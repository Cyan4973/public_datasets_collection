# ATLAS 13 TeV POWHEG-BOX-V2 ttbar LHE: parton-level particle mass M and momentum PX (float64)

Source: CERN Open Data Portal record **atlas-160004**, "ATLAS 13TeV ttbar LHE data set"
(DOI [10.7483/OPENDATA.ATLAS.2T7C.UBKU](https://doi.org/10.7483/OPENDATA.ATLAS.2T7C.UBKU)),
license **CC0-1.0** (record API: `"license": {"attribution": "CC0-1.0"}`; citation of the
data and acknowledgement of the ATLAS collaboration requested).

The record holds 12,000 files (405.9 GB, 198 M events), all from one ATLAS MC task,
`TXT.14796725` (mc15_13TeV): next-to-leading-order POWHEG-BOX-V2 `hvq` top-pair events at
√s = 13 TeV with NNPDF3.0 (lhans 260000), hdamp 258.75 and `bmass_lhe 4.95`. Each file has
16,500 matrix-element events with 193 event weights.

## What is collected

48 complete LHE files at evenly spaced positions `round(i*11999/47)`, i = 0..47, of the
key-sorted listing (`TXT.14796725._000001` … `_013227`). They are pinned in `files.tsv` by
key, exact size and the adler32 that the portal publishes in the record's `_files` list,
1,623,709,200 bytes in total. Every file was generated with its own random seed (`iseed`
1788001, 1790793, … in the header). The probe confirmed that the content differs between files.

For each file, two primary series, one sample each (about 214k values, ~1.7 MB):

| series | LHE column | content |
|---|---|---|
| `lhe_particle_mass_m_f64` | 11, `M` (GeV) | generated mass of every particle entry |
| `lhe_particle_px_f64` | 7, `PX` (GeV) | lab-frame momentum x-component of every particle entry |

Values follow file order: event by event, then particle by particle within each event. All
`ISTUP` entries are kept: the two incoming partons (−1), the t/t̄/W± resonances (2) and the
final-state partons and leptons (1). There are typically 12–13 entries per event.

### About M

M is the physical mass in GeV that the generator writes for each entry. It is **not** a
species code. Measured on the probe (6 files × ~12.6k entries):

- Breit-Wigner-sampled virtual masses of t, t̄, W+ and W− (continuous, 10 digits; about 4 of
  ~13 entries per event).
- Tiny numerical residual masses of real-emission gluons (≈1e-6 GeV, many distinct values).
- Generator-assigned on-shell masses of the other species: 0 for g, γ and ν (21.4%),
  4.95 b (15.4%), 0.32 u/d (11.9%), 0.5 s (5.3%), 1.55 c (5.3%), 0.1057 μ, 1.777 τ and
  0.00051 e (~1.7% each).

The largest single-value share is about 21%, well below the 80% fill threshold. build and
verify reject any sample whose top value reaches 80%. The probe's distinct-value ratio was 0.31.

### About PX

PX is exactly 0 for the two incoming partons (≈15.4% of entries). Every other entry is a
dense 10-significant-digit decimal (distinct ratio about 0.85). PY, the azimuthal sibling of
PX, is not emitted (same statistics, so it would be a sibling clone). PZ and E are not emitted
either: they probed as Strict v2 clones of existing families (fdist ≈ 0.03). The 193 per-event
weights are not emitted: the nominal weight is a constant ±735.79 (unweighted events), and the
variations form a multi-column table.

## Pipeline

- `download.sh` fetches the record JSON and checks the title, the CC0-1.0 license, the DOI,
  the 12,000-file listing, and that every pinned key still has the pinned size and adler32.
  It then fetches each tarball from
  `https://opendata.cern.ch/eos/opendata/atlas/rucio/mc15_13TeV/<key>`. This path honours
  Range; the `/record/.../files/` path does not. Transfers use
  `curl -fL -C - --retry 10 --speed-limit 1024 --speed-time 120` into `.part` files, with no
  `--max-time`. Each file must then pass the exact size and adler32 checks and a semantic
  check before it is renamed: one ustar member `<key stem>.events`, a POWHEG-BOX-V2 LHE 3.0
  header, at least one `<event>`, and a closing `</LesHouchesEvents>`.
- `build.sh` streams each tarball with `tarfile` mode `r|gz` and extracts nothing to disk.
  It walks every `<event>` block. The first line gives NUP, the next NUP lines are particle
  lines `IDUP ISTUP MOTH1 MOTH2 ICOL1 ICOL2 PX PY PZ E M VTIM SPIN`, and `<rwgt>`/`<wgt>`/`#`
  lines up to `</event>` are skipped. It packs `float(tok[10])` and `float(tok[6])` as `<f8`.
  The index min/max come from the stored doubles. A header `numevts` that differs from the
  parsed event count is logged as a warning; it is not fatal, because adler32 already pins
  the published bytes.
- `verify.sh` re-reads every whole member, splits events with an independent regex, re-parses
  them, and byte-compares every sample. It also checks the index fields, sha256 and stored
  min/max, rejects non-finite, constant, sub-1000-value or ≥80%-single-value samples, and
  checks the manifest `sample_count`/`total_size_bytes`.

Realized output (build of 2026-12-21): 48 samples per series, 10,295,948 values and
82,367,584 bytes per series (164,735,168 bytes total), 214,496–214,500 values per sample
(16,500 events × ~13 entries). Each sample is one complete LHE file, the natural record, so
nothing is sharded or concatenated. No file had a `numevts` mismatch.

Realized per-sample statistics (all 48 files): M top-value (0.0) share 0.213–0.215,
distinct ratio 0.312, range 0 … 243.94 GeV; PX exact-zero share 0.1538 (= 2/13: the two
incoming partons of the 13-entry events), distinct ratio 0.846, range −1642.9 … 1585.7 GeV.
Because nearly every event has 13 entries in a fixed ISTUP/role order, both series carry a
period-13 positional structure.

## Caveats

- This is Monte Carlo generator output (simulation), not a detector measurement. It is still
  native numeric content.
- About 64% of M entries are per-species constants, as described above.
- The extraction ratio is about 10% (33.8 MB downloaded per file, about 3.4 MB kept), because
  each file also carries E/PY/PZ and the 193 weights.
- The 10-digit decimals are not float32-exact, except for the constants and zeros. float64
  is the honest width.
- Strict v2 `zlsim gate` on the full 48-file build: verdict STRONG, no redundant series, no
  sibling clones, no fill or interleave warnings. M: own ratio 3.92, nearest fdist 0.422
  (NASA POWER precipitation), WHO GISAH at 0.436. PX: own ratio 1.35, nearest fdist 0.161
  (DESI redrock coefficients, d_bf 0.072, c_top3 0.093, not a clone). That is just above the
  0.15 fdist threshold, so PX is the closer of the two to existing material.
