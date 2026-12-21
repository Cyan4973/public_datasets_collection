# ATLAS Open Data event generation: Pythia8 particle status codes of full HepMC event records (POWHEG+Pythia8+EvtGen WH->qqbb), uint8

Source: ATLAS Open Data event-generation release `2025r-evgen-13tev`, umbrella
record [160000](https://opendata.cern.ch/record/160000) on the CERN Open Data
Portal ("HEPMC format 13 TeV proton-proton Open Data from the ATLAS
experiment", DOI 10.7483/OPENDATA.ATLAS.XPJL.4L42).

License: **CC0-1.0**. The record API declares
`"license": {"attribution": "CC0-1.0"}`, and its usage text says: "The event
generation output provided by the ATLAS experiment in HEPMC format is released
under a CC0 license; citation of the data and acknowledgement of the
collaboration is requested." The official metadata service (atlasopenmagic,
`/releases/lean`) describes `2025r-evgen-13tev` as "2025 Open Data for
research release for event generation at 13 TeV
(https://opendata.cern.ch/record/160000)". `download.sh` re-checks all of these
on every run. The two DSIDs used here are listed by that release, but they do
not appear in child record 160002. Their CC0 coverage therefore rests on the
umbrella record and on the release-to-record link.

## Material

A Monte Carlo generator writes out an event record. A HepMC2 `IO_GenEvent`
event is an `E` line followed by `V` (vertex) and `P` (particle) lines, which
together hold the whole generation history: incoming protons, hard process,
MPI, initial- and final-state shower branchings, beam remnants,
hadronization, decays and final-state particles. Each `P` line is

```
P barcode pdg_id px py pz e m status theta phi end_vertex n_flow [flow...]
```

The recipe emits **field 9, `status`**, for every particle of every complete
event, in stored order. These are Pythia8's native process-step codes, which
ATLAS keeps unchanged in its HepMC export:

| code | meaning |
|---|---|
| 4 | incoming beam proton |
| 21-23 | hard process (incoming / intermediate / outgoing) |
| 31-33 | multiparton interactions |
| 41-44 | initial-state radiation (44 = recoiler copies; long chains) |
| 51-53 | final-state radiation (51,51,52 branching triplets) |
| 61-63 | beam-remnant treatment |
| 71-74 | hadronization preparation |
| 2 | decayed particle (Pythia/EvtGen decays) |
| 1 | final-state particle |

Probe statistics (3 x 8 MiB prefixes, 365 events): 22 distinct codes. Events
hold 330 to 3,849 particles, median 1,736. Shares: 1 27%, 51 18%, 2 14%,
62 9%, 52 8%, 71 7%, 44 5%, 73 4%, plus the rarer codes. The stream mixes a
sparse alphabet with strong record-order structure: long 44 runs, periodic
51,51,52 triplets, 62/71/73 blocks, and 2/1 decay tails.

PDG IDs and barcodes are identifiers and are not emitted. Kinematics
(px..m) are float64 text and belong to a different width and family.

## Homogeneity and scope

Only two sibling DSIDs from one job-option family are used:

| DSID | physics_short | files used |
|---|---|---|
| 346639 | PowhegPythia8EvtGen_NNPDF3_AZNLO_WmH125J_MINLO_qqbb_VpT | HEPMC.49926822._000001..000010 |
| 346640 | PowhegPythia8EvtGen_NNPDF3_AZNLO_WpH125J_MINLO_qqbb_VpT | HEPMC.49926824._000001..000010, _000021..000025 |

The two share everything: generator chain `Powheg(v.2_r3376)+Pythia8(v.240p3)+EvtGen(v.1.6.0)`,
AZNLO tune, NNPDF30NLO PDF, AthGeneration_21.6.10 with e-tags e7745_e7400_e8622,
and HepMC2 output. They differ only in the W charge. Sherpa and Herwig samples
use different status vocabularies (a Sherpa probe showed only 1/2/3/4/11), as
do other Pythia8 versions and tunes, so none are mixed in.

Each full file holds 6,000 events (about 400 MB gzip, about 1.5 GB of text).
The recipe takes a **fixed 32 MiB gzip prefix** of each of the 25 files,
838,860,800 bytes in total. The realized build holds 477 to 510 complete
events per file, **12,563 events** overall (median 1,661 particles per event)
and **21,347,727 bytes** of uint8 primary data. Every
complete event in each prefix is kept, in stored order, with no size or
content filter.

## Pipeline

- `download.sh`
  1. Fetches record 160000, atlasopenmagic `/releases/lean` and
     `/metadata/2025r-evgen-13tev/{346639,346640}`, then asserts the license,
     the release-to-record link, the generator, tune, PDF, e-tag and HepMC
     version, and that each `file_list` equals the names pinned in
     `selection.tsv`.
  2. For each pinned file, downloads bytes `0..33554431` with ranged curl,
     resuming manually from the current `.part` offset, with stall
     detection and no `--max-time`. Every response must be HTTP 206 with
     `Content-Range: bytes <from>-33554431/<pinned full size>`; a changed
     upstream object fails here. `--max-filesize` refuses a 200 response
     that ignored the range.
  3. Validates each prefix: gzip magic, `HepMC::Version 3.03.01` and
     `IO_GenEvent-START_EVENT_LISTING` header, and at least 200 complete,
     internally consistent events.
- `build.sh` runs the parser self-test on synthetic HepMC text (truncated
  prefix, end-of-listing, multi-member gzip, fatal bad code, vertex mismatch
  and version cases). It then runs `scripts/hepmc_status.py build`, which
  streams each prefix through `zlib.decompressobj(31)` and splits lines. An
  event counts as complete only when the next `E` line or `END_EVENT_LISTING`
  has been seen; the event still open at the end of the prefix is dropped.
  Integrity checks: the number of `V` lines must equal the vertex count on
  the `E` line, and the number of `P` lines must equal the sum of
  orphan-incoming plus outgoing counts over vertices. Statuses must be in
  {1, 2, 4} U {11..99, units digit not 0}; anything else is fatal. Outputs:
  `samples/<id>/hepmc_particle_status_u8/dsid<DSID>_f<part>_e<event>.bin`,
  `index/<id>/samples.jsonl` (with sha256, min/max, DSID, source file and
  event number), and `filtered/<id>/build_stats.json` (status histogram and
  per-file counts).
- `verify.sh` (`scripts/verify_status.py`) re-derives every event with a
  separate decoder (a `gzip.GzipFile` line reader that keeps only
  newline-terminated lines and treats `EOFError` as the end of the prefix)
  and compares every sample byte for byte. It also checks the index fields,
  sha256 and min/max, and the manifest totals. It rejects unknown codes,
  degenerate events (fewer than 100 values or fewer than 8 distinct codes),
  duplicate samples, files with fewer than 200 events, a global distribution
  with fewer than 15 codes or one code above 50%, missing core Pythia8 step
  codes, and violations of the floor or the cap.

## Known caveats

- Status is a categorical process code, not a physical magnitude. Its ranges
  are ordinal by generation stage, and it is the generator's primary
  per-particle state classification, emitted natively.
- The extraction ratio is low: about 68 KB of gzip per event for about 1.7 KB
  kept. The kept signal (about 21 MB, about 12k events) is still well above
  the floors, and the screener capped the download near 0.84 GB.
- The bytes of a range prefix have no upstream checksum. Identity rests on the
  pinned full object size, checked through Content-Range, plus semantic
  decoding.
- Early Strict v2 probe (365 events): verdict STRONG. Nearest family is
  `noaa_coastal_maine_topobathy_classification_u8` at fdist 0.38; production
  gap is -14.6%; no clones.
