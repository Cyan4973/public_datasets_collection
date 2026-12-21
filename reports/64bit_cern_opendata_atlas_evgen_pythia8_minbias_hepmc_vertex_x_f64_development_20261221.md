# ATLAS Open Data Pythia8 minimum-bias HepMC vertex x float64 development

## Outcome

Accepted `cern_opendata_atlas_evgen_pythia8_minbias_hepmc_vertex_x_f64`. It holds the generated vertex position x (mm) of every vertex in the full HepMC2 event record of 13 TeV pp inelastic minimum-bias events. ATLAS generated them with Pythia 8.243p4 (A3 tune, NNPDF2.3LO, SoftQCD inelastic) plus EvtGen 1.7.0. There is one native float64 series.

The corpus already holds two families from ATLAS event generation:

- `cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8`: same record 160000, but different DSIDs and files, and a different quantity (u8 Pythia8 status codes).
- `cern_opendata_atlas_powheg_ttbar_lhe_parton_mass_px_f64`: LHE parton kinematics.

No local or downstream family, at any width, carries generator vertex or decay displacements. The novelty is therefore labelled `new_quantity`.

## Source and rights

- Source: ATLAS Open Data event-generation release `2025r-evgen-13tev`, CERN Open Data umbrella record 160000, DOI 10.7483/OPENDATA.ATLAS.XPJL.4L42.
- DSID 800028: `Py8EG_A3NNPDF23LO_minbias_inelastic_low`, e-tag e7793, AthGeneration 21.6.12.
- Files: 500 job files `HEPMC.50010106._NNNNNN.gz.1` of 10,000 events each, about 175 MB of gzip per file.
- License: CC0-1.0.
  - The record API says `"license": {"attribution": "CC0-1.0"}`.
  - The usage text says "The event generation output provided by the ATLAS experiment in HEPMC format is released under a CC0 license".
  - atlasopenmagic `/releases/lean` maps the release to record 160000, and `/metadata/2025r-evgen-13tev/800028` lists the 500 files.
  - `download.sh` re-checks all of this on every run.
- Access: anonymous HTTPS byte-range GETs from the EOS endpoint, no credentials. The data is Monte Carlo simulation and contains no personal data.

## Shape and conversion

- Selection: every 5th name of the sorted 500-file list, 100 files from `_000001` to `_000500`.
- Pinning: each file is pinned by full Content-Length, upstream ETag and the sha256 of its 8 MiB prefix (bytes 0..8,388,607).
- Sample: the x values of all complete events inside the file's prefix, in stored order (event by event, vertex by vertex). An event is complete only when the next `E` line has been seen; the event open at the end of the prefix is dropped.
- Why file-level: a single event has a median of about 150-176 vertices, below the 1,000-value floor. The job file is therefore the sample unit, as in the accepted LHE event-file family. The prefix bounding follows the accepted WH HepMC recipe on the same record.
- Conversion: `float()` of V-line field 3, packed `<d`. There is no rescaling and no event or value filtering.
- Per-event integrity checks:
  - exactly one `U GEV MM` line
  - V-line count equals the E-line declaration
  - P-line count equals the orphan+outgoing sum
  - finite x
  - no duplicate event number within a file
- Not emitted: y (the symmetric sibling), z and ct.
- Zeros: about 82% of values are the literal token `0` that the generator writes for prompt vertices (beam, MPI, shower, remnants). They are genuine origin positions, not a missing code, and are kept.

## Accepted output

- Samples: 100, one per job file
- Events: 47,672 (425-533 per file)
- Values: 12,683,203 float64; 101,465,624 bytes
- Values per sample: 125,260 to 128,020, median 126,811
- Sign and zero shares: zeros 81.90% overall (81.27-82.59% per file), positive 9.04%, negative 9.06%
- Non-zero |x|: 4.64e-23 mm to 11.42 mm. The distribution is bimodal, with peaks near 1e-16 mm (very short-lived resonance decays) and 1e-5 mm (weak decays), plus a tail to the mm scale for strange hadrons.
- Download: 838,860,800 prefix bytes plus about 53 KB of metadata JSON
- Strict v2: STRONG.
  - Nearest family `ibc_zmap_f64` at fdist 0.5645 (d_bf 0.40, c_top3 0.40).
  - best_bf 6.33, top operation `zl.sparse_num`, production gap +0.56%.
  - No redundant series, no sibling clones, no interleave warnings.
  - The one-value fill warning (mode share 0.82) is justified above.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it exits 0 (`verify=ok samples=100 events=47672 values=12683203`). It re-derives every sample with an independent `gzip.GzipFile` decoder and byte-compares samples, sha256, min/max, event counts and the manifest totals.
- **Prefix pinning:** I recomputed the sha256 of all 100 local prefixes and all match `selection.tsv`.
- **Raw text vs bytes:**
  - In the first 400 KB of `_000251`, x is the literal `0` for prompt vertices and a 14-15-character `%.8e` token otherwise.
  - x is non-zero exactly when y, z and ct are (0 exceptions).
  - Every stored non-zero value round-trips through `%.8e`. 0 non-zero values are f32-exact, so f64 is the honest width. There is no -0.0.
- **Distributions:** five samples spread across the selection have consistent zero shares, sign balance, magnitude medians and roughly 22.3k-22.6k distinct values each.
- **Duplicates:**
  - Cross-sample overlap of distinct non-zero values is 0.49%.
  - Event-level hashing over 25 files found 77 repeated x-sequences, all tiny all-zero events (4-11 vertices, no decays). These are genuine, not duplicated content.
  - Event numbering is an ATLAS export quirk: the first event in each file carries the job offset, and the rest run 2, 3, …. The duplicate check is per file, which is correct.
- **Locality and safety:** `build.sh` and `verify.sh` make no network calls, and a credential grep of all scripts found nothing.
- **License:** confirmed in the local `record_160000.json`, which the driver's download run refreshed today, together with the atlasopenmagic release mapping and the DSID metadata.
- **Novelty:**
  - `novelty.py --terms` matches only the WH status-u8 recipe.
  - `--type` and `--instrument` find nothing. `--archive` finds only the WH recipe.
  - `--url` crashes on a malformed corpus URL (a known tooling bug), so I grepped the manifests by hand: `50010106` and `800028` appear in no other recipe.
  - Downstream le-u64 HEP names are fit chi2 values, event numbers and offsets.
- **Caveats (non-blocking):**
  - Each sample is a fixed leading byte range of the job file rather than the whole file. Whole files would mean a 17 GB download and more than 2 GB of output for 100 seeds.
  - The data is simulation, as in the accepted LHE and HepMC precedents.
  - The manifest and README describe the smallest values (~1e-21 mm) as "fm-scale". That is imprecise: 1 fm = 1e-12 mm, and the observed small-value peak sits near 1e-16 mm. This is a wording issue only; it has no effect on the bytes.
