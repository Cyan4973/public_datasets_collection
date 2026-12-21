# ATLAS Open Data event-generation HepMC particle status uint8 development

## Outcome

Accepted `cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8` from ATLAS Open Data event-generation release `2025r-evgen-13tev`.

This is the first generator-record material in the corpus. Each sample holds the native Pythia8 status code of every particle in one complete generated event, read from the full HepMC2 event record:
- 4: beam;
- 21-23: hard process;
- 31-33: MPI;
- 41-44: ISR;
- 51-53: FSR;
- 61-63: beam remnants;
- 71-74: hadronization;
- 2: decayed;
- 1: final state.

The codes are emitted in stored record order. That order follows the shower history, which gives long 44 runs, 51,51,52 branching triplets, 62/71/73 blocks and 2/1 decay tails.

Neither the local nor the downstream corpus has HepMC or generator-record material at any width. The downstream ATLAS families are reconstructed analysis ntuples at 32 bits.

## Source and rights

- **Source:** the CERN Open Data Portal, umbrella record 160000, "HEPMC format 13 TeV proton-proton Open Data from the ATLAS experiment" (DOI 10.7483/OPENDATA.ATLAS.XPJL.4L42).
  - The record describes itself as the single entry point for all ATLAS HEPMC open data: 2,671 files, 24.19M events.
  - It is reached through the official atlasopenmagic API. `/releases/lean` maps `2025r-evgen-13tev` to `record/160000`, and `/metadata/2025r-evgen-13tev/{346639,346640}` lists the 25 files.
- **Files:** 25 files on `opendata.cern.ch/eos/opendata/atlas/rucio/mc16_13TeV/`. Each one is pinned in `selection.tsv` by its full content length (390,574,454 to 407,503,989 bytes).
  - DSID 346639 (W−H): `HEPMC.49926822._000001..000010`.
  - DSID 346640 (W+H): `HEPMC.49926824._000001..000010` and `_000021..000025`.
- **License:** CC0-1.0. The record API declares `license.attribution = "CC0-1.0"`. Its usage text reads: "The event generation output provided by the ATLAS experiment in HEPMC format is released under a CC0 license". `download.sh` re-checks the license, the release-to-record link, the generator chain, tune, PDF, e-tag, HepMC version and file list on every run.
- **Coverage caveat:** these DSIDs are not listed in child record 160002. Their CC0 coverage rests on the umbrella record and on the release mapping.
- **Personal data:** none; this is Monte Carlo simulation.

## Shape and conversion

- **Natural record:** one complete generated event, meaning an `E` block with all of its `V` and `P` lines. One sample is one event.
- **Download:** a fixed 32 MiB gzip prefix of each file, 838,860,800 bytes in total.
  - Every response must be HTTP 206 with a Content-Range total equal to the pinned full size.
  - Every prefix must decode with the `HepMC::Version 3.03.01` / IO_GenEvent header and hold at least 200 consistent events.
- **Decode:** `zlib.decompressobj(31)` streaming, then `int(fields[8])` of each `P` line, unchanged, written as uint8.
  - An event is kept only once the next `E` line or END_EVENT_LISTING has been seen, so the trailing partial event is dropped.
  - Each event must pass two checks: V-line count equals the E-line vertex count, and P-line count equals the summed orphan plus outgoing particles.
  - Codes outside {1,2,4} ∪ {11..99 with a nonzero units digit} are fatal.
  - No event is filtered.
- **Homogeneity:** one generator chain, Powheg(v.2_r3376)+Pythia8(v.240p3)+EvtGen(v.1.6.0), with the AZNLO tune, NNPDF30NLO and AthGeneration 21.6.10 (e7745). The two DSIDs differ only in the W charge.

## Accepted output

- Series: `hepmc_particle_status_u8` (primary, native_numeric, uint8)
- Samples: 12,563 (5,114 from DSID 346639 and 7,449 from DSID 346640)
- Events per file: 477-531 (the README says 477-510; that range is a documentation slip)
- Primary values = bytes: 21,347,727
- Values per event: minimum 296, median 1,661, maximum 4,590
- Distinct codes: 23
- Largest code counts:

| Code | Count |
|---|---|
| 1 | 5,829,850 |
| 51 | 3,764,201 |
| 2 | 2,922,832 |
| 62 | 1,988,325 |
| 52 | 1,674,360 |
| 71 | 1,596,362 |
| 44 | 1,079,323 |
| 73 | 786,887 |

- Codes 4, 21 and 22 each occur 25,126 times (two per event). Code 91 occurs 11 times.
- Aggregate SHA-256 over the samples in index order: `bc6a8a239c24775b438ed59fadddd48671c74cb88226a135e6294bbb7a54c972`
- Strict v2: **STRONG**.
  - Nearest family: `local:noaa_coastal_maine_topobathy_classification_u8`, at fdist 0.350, d_bf 0.275 and c_top3 0.315.
  - best_bf 5.25 via `zl.field_lz`; gap_pct −16.77.
  - No redundant series and no sibling, fill or interleave warnings.

## Judge checks

- **Gate and verify:**
  - `gate.py` passed with no warnings.
  - `verify.sh` was re-run by the judge and printed `verify=ok`. It re-decodes independently with gzip.GzipFile and compares byte for byte, along with sha256, min/max and the manifest totals.
  - `build.sh` uses only local prefixes. Its synthetic self-test passed according to build.latest.log.
- **Field identity:** raw P lines of `HEPMC.49926824._000005` show field 9 = 21,21,22,22,23,23,51,51,52, matching the sample bytes.
- **Byte statistics** (stdlib Python):
  - Every sample has min 1, and max is in {71, 72, 73, 74, 91}.
  - Each sample holds 13-22 distinct codes.
  - The status shares of the two DSIDs agree to about 0.003.
  - Code 91 always appears in the same motif (`…52, 2, 91, 73…`), so it is native output.
- **Rights:** the judge read the live `record_160000.json` and the atlasopenmagic release and DSID JSON that download.sh fetched today.
- **Novelty:**
  - `novelty.py --terms` found no HepMC, generator or evgen family locally or downstream. `--type/--instrument/--archive` returned 0 matches.
  - `--url` crashed inside novelty.py (Invalid IPv6 URL), so the judge grepped all manifests for opendata.cern.ch, atlasopenmagic and HEPMC instead. The only hits are JADE u16 (accepted) and an unrelated staging LHE f64 recipe.
- **Categorical codes:** accepting categorical code streams has precedent (MIT-BIH annotation codes, ChromHMM states, LAS classification).
- **Volume:** 8.4% of the 150k-event population, behind an 839 MB download. About 2.5% of the downloaded bytes are kept, but the kept signal is 21 MB and no leaner source of per-particle status exists.
- **Not fixed:** the README's per-file range "477 to 510" should read "477 to 531". This does not affect totals or scope.
