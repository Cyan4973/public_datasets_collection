# ATLAS POWHEG ttbar LHE parton mass and PX float64 development

## Outcome

Accepted `cern_opendata_atlas_powheg_ttbar_lhe_parton_mass_px_f64`. It holds per-particle parton-level kinematics from complete ATLAS POWHEG-BOX-V2 `hvq` top-pair Les Houches event files at √s = 13 TeV. There are two native float64 series: generated mass M and lab-frame momentum component PX, both in GeV.

The corpus has no local LHE or event-generator kinematics family. The accepted `cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8` comes from a different record (160000), a different format (HepMC2) and a different quantity (u8 Pythia8 status codes). Downstream, LHE particle kinematics exist only at 32-bit, as CMS NanoAOD `LHEPart_mass/pt/eta/phi`. The downstream `le-u64/cms__collection10` holds only cumulative u64 collection offsets. The novelty is therefore labelled `new_content_same_modality`, not `new_source`.

## Source and rights

- Source: CERN Open Data Portal record `atlas-160004`, "ATLAS 13TeV ttbar LHE data set", DOI 10.7483/OPENDATA.ATLAS.2T7C.UBKU
- Upstream: 12,000 files, 198 M events, 405.9 GB, all from ATLAS MC task `TXT.14796725` (mc15_13TeV; NNPDF3.0 lhans 260000, hdamp 258.75, bmass_lhe 4.95)
- Retrieved: 48 files at key-sorted positions `round(i*11999/47)`, `_000001` … `_013227`, each pinned by exact size and the portal-published adler32; 1,623,709,200 bytes in total
- License: CC0-1.0. The record API says `"license": {"attribution": "CC0-1.0"}`. The record page says "These open data are released under the Creative Commons Zero v1.0 Universal license." Citation of the DOI is requested.
- Access: anonymous HTTPS from the EOS endpoint, which supports Range, with resumable stall-bounded curl. There are no credentials. The data is Monte Carlo simulation, so it contains no personal data.

## Shape and conversion

Each natural record is one LHE file: a single-member ustar inside gzip holding ~162 MB of LHE 3.0 text with 16,500 events. Almost every event has 13 particle entries in a fixed role order:

1. two incoming partons
2. t, t̄
3. the real-emission parton
4. W⁺, b, W⁻, b̄
5. four W decay products

For each file, build.sh streams the member without extracting it to disk. It reads NUP and then exactly NUP particle lines, and skips the `<rwgt>`/`<wgt>` lines. It packs `float(tok[10])` (M) and `float(tok[6])` (PX) as little-endian float64 in file order. All ISTUP values (−1, 2, 1) are kept.

M is the physical mass the generator writes:

- Breit-Wigner masses of t/t̄ (median 172.5 GeV) and W± (median 80.4 GeV), about 4 of 13 entries
- tiny real-emission residual masses
- generator on-shell constants for the other species (0, 0.32, 0.5, 1.55, 4.95 GeV and the lepton masses)

PX is exactly 0 for the two incoming partons and a dense 10-digit decimal otherwise.

Several columns are not emitted:

- PY, the azimuthal sibling of PX
- PZ and E, which probed as Strict v2 clones
- the 193-column weight table (nominal weight constant, variations multi-column)

The source decimals are `%.9E`, so values are not float32-exact except zeros and constants, and float64 is the honest width.

## Accepted output

- Samples: 48 per series, 96 in total
- `lhe_particle_mass_m_f64`: 10,295,948 values, 82,367,584 B; range 0 … 243.9 GeV; top value 0.0 at 21.4%; distinct ratio 0.312
- `lhe_particle_px_f64`: 10,295,948 values, 82,367,584 B; range −1642.9 … 1585.7 GeV; exact-zero share 0.1538; distinct ratio 0.846
- Primary total: 20,591,896 values, 164,735,168 B
- Per-sample values: 214,496–214,500 (median 214,499)
- Events: 16,500 in every file, equal to the header `numevts`
- Strict v2: STRONG
  - M: nearest `nasa_power_precip_prectotcorr_f64`, fdist 0.422; gap −8.2%
  - PX: nearest `desi_redrock_coeff_f64`, fdist 0.161, d_bf 0.072, c_top3 0.093, not a clone
  - No redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it; it exits 0. It re-parses all 48 whole members with an independent regex split and byte-compares all 96 samples. It also checks sha256, stored-dtype min/max, finiteness, the fill share and the manifest totals.
- **Spot re-parse:** a separate stream parser of my own on the first 3,000 events of `_004389` matched the stored M and PX doubles exactly. NUP was 13 for 2,999 events and 12 for 1.
- **Byte statistics:** struct inspection of 5 files spread across the selection gave consistent ranges and shares in every file. Every value round-trips through `%.9e`, so the values carry 10 significant digits. The f32-exact share is limited to zeros and constants. Cross-file value-set overlap is ~0.1% for PX, so the files are not near-duplicates; each file has its own `iseed`.
- **Per-species M:** t/t̄/W± values are all distinct with physical medians. Quark and lepton entries carry only their on-shell constant (or 0 for incoming partons). These are physical masses, not species codes.
- **File selection:** files.tsv equals the evenly spaced positions of the key-sorted record listing, matching key, size and adler32.
- **License:** confirmed in the local record JSON and on the live record page. A credential grep of the scripts found nothing.
- **Novelty:** `novelty.py --terms` and `--type/--instrument/--archive` found no LHE family locally. `--url` crashes on a malformed URL elsewhere in the corpus (a tooling bug), so I grepped the host manually: only the JADE and ATLAS HepMC recipes use opendata.cern.ch, and they use different records and files. I inspected the downstream 64-bit `cms__collection10` pages and found only offsets.
- **Caveats:** the M series is ~64% per-species constants, PX sits 0.011 above the fdist threshold, the data is simulation, and the extraction ratio is ~10%. None of these blocks acceptance: the kept signal is 165 MB of native, physically meaningful values, and the tar.gz offers no source-side projection.
