# ATLAS Open Data event generation: HepMC vertex x coordinate of Pythia8 A3 inelastic minimum-bias events (DSID 800028), float64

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
(https://opendata.cern.ch/record/160000)", and
`/metadata/2025r-evgen-13tev/800028` lists DSID 800028 with its 500 files in
that release. `download.sh` re-checks the license field, the exact CC0
sentence, the release-to-record link and the DSID metadata on every run. This
is the rights chain the accepted
`cern_opendata_atlas_evgen_powheg_pythia8_wh_hepmc_status_u8` relies on.

## Material

DSID 800028, `Py8EG_A3NNPDF23LO_minbias_inelastic_low`: "Low-pT inelastic
minimum bias events for pile-up, with the A3 NNPDF23LO tune and EvtGen".
Generator `Pythia8(v.243p4)+EvtGen(v.1.7.0)`, A3 tune, NNPDF2.3LO PDF,
AthGeneration 21.6.12, e-tag e7793, 13 TeV pp. The DSID has 500 job files
(`HEPMC.50010106._NNNNNN.gz.1`, parts 1..504 with 432, 481, 489 and 499
absent) of 10,000 events each, about 175 MB of gzip each, written by the
HepMC 3.03.01 writer in HepMC2 `IO_GenEvent` ASCII.

Each event is an `E` line, then `N`/`U`/`C`/`F` header lines, then `V`
(vertex) and `P` (particle) lines. A vertex line is

```
V barcode id x y z ct n_orphan n_out n_weights [weights...]
```

The recipe emits **field 3, `x` (mm)**, of every vertex of every complete
event, in stored order. Prompt vertices (beam incoming, MPI and shower
history, beam remnants, string fragmentation) are written as the literal `0`.
Hadron and tau decay vertices from Pythia8/EvtGen are written as `%.8e`
(9 significant digits) and carry the signed transverse displacement. From
two 8 MiB probe prefixes (parts 000001 and 000496, 957 events, 254,082
vertices):

- exact zeros 81.9% (82.1% and 81.7% per file), positive 9.0%, negative 9.1%
- non-zero |x| runs from 1.4e-21 mm (fm-scale string-breaking vertices)
  through about 1e-5 mm (median, charm/beauty and tau decays) up to 3.7 mm
  (strange-hadron decays)
- 167 to 176 vertices per event (median), so a single event is below the
  1,000-value per-sample floor. That is why the sample is the job file.

**The 82% zero share is genuine content, not a fill value.** The zero runs
are the prompt part of the generation history, and the non-zero blocks are
decay chains. Removing zeros would be a local selection that destroys the
record structure, so they are kept. The Strict v2 gate reports a one-value
fill warning (mode share >= 80%) for this reason.

y is the symmetric sibling of x (same regime) and is not emitted. z
(longitudinal, a different scale) and ct (time) are not emitted either.
Particle IDs, barcodes and momenta are out of scope.

## Homogeneity and scope

- One DSID, one job option, one generator version and tune, one unit (mm),
  one field. The other DSIDs of the release are not mixed in: hard-process
  samples (ttbar, WH, ...) have different decay content, and the high-pT
  minimum-bias DSID 800029 is a different regime.
- **Files:** every 5th name of the sorted 500-file list, giving 100 files
  from part 000001 to part 000500. They are pinned in `selection.tsv` with
  their full content-length and ETag, plus a prefix sha256 column.
  `download.sh` enforces that column on every run and records the
  realized list in `downloads/<id>/prefix_sha256.tsv`.
- **Per file:** the leading 8,388,608 bytes (8 MiB) of the gzip stream. All
  complete events inside it are kept, in stored order, with no event or
  value filtering. The probes held 455 and 502 complete events, about
  127,000 vertices, about 1.0 MB of float64. The event still open at the
  end of the range is dropped.
- **Sample:** one per file,
  `samples/<id>/hepmc_vertex_x_mm_f64/hepmc50010106_f<part>.bin`.
- **Download:** 100 x 8 MiB = 838,860,800 bytes of payload plus about 53 KB
  of metadata JSON.
- **Realized output:** 100 samples, 47,672 complete events (425 to 533 per
  file), 12,683,203 values, 101,465,624 bytes. Values per sample run from
  125,260 to 128,020 (median 126,811). Exact zeros are 81.90% overall (81.3%
  to 82.6% per file), positive values 9.04%, negative 9.06%. Non-zero |x|
  runs from 4.6e-23 mm to 11.4 mm.

## Pipeline

- `download.sh`
  1. Fetches record 160000, atlasopenmagic `/releases/lean` and
     `/metadata/2025r-evgen-13tev/800028` with curl. It then asserts the
     license and the CC0 sentence, the release-to-record link, the physics
     short name, generator, tune, PDF, e-tag and HepMC version, a 500-entry
     file list, and that the pinned names are exactly every 5th listed name.
  2. Downloads bytes `0..8388607` of each pinned file with ranged curl. It
     resumes manually from the current `.part` offset, detects stalls with
     `--speed-limit 1024 --speed-time 120`, and sets no `--max-time`. Every
     response must be HTTP 206 with
     `Content-Range: bytes <from>-8388607/<pinned full size>` and the pinned
     ETag. `--max-filesize` refuses a 200 response that ignored the range.
  3. Validates each prefix: size, the pinned sha256 when present, gzip
     magic, the `HepMC::Version 3.03.01` and
     `IO_GenEvent-START_EVENT_LISTING` header, at least 300 complete,
     internally consistent events, and a zero share in [0.5, 0.95].
- `build.sh` first runs the parser self-test on synthetic `IO_GenEvent`
  text. The cases cover a truncated stream, a byte-range cut inside deflate,
  end-of-listing, multi-member gzip, little-endian sign-bit placement, and
  six fatal inputs: vertex/particle count mismatch, wrong version, wrong or
  missing units line, non-finite x, and an extra `P` line. It then runs
  `scripts/hepmc_vertex_x.py build`, which streams each prefix through
  `zlib.decompressobj(31)`. An event counts as complete only when the next
  `E` line or `END_EVENT_LISTING` has been seen. Integrity checks per event:
  - exactly one `U GEV MM` line
  - the number of `V` lines equals the vertex count on the `E` line
  - the number of `P` lines equals the sum of orphan-incoming plus outgoing
    counts over vertices
  - no duplicate event numbers

  x is `float()` of the token, packed `<d`. Index min/max are computed from
  the stored float64. The build writes `index/<id>/samples.jsonl` (with
  sha256, min/max, zero fraction, source file, event range and event count)
  and `filtered/<id>/build_stats.json`.
- `verify.sh` (`scripts/verify_vertex_x.py`) re-derives every sample with a
  separate decoder: a `gzip.GzipFile` line reader that keeps only
  newline-terminated lines, treats `EOFError` as the end of the prefix, and
  packs each value separately. It compares the result byte for byte with the
  samples, index fields, sha256, min/max and manifest totals. It rejects:
  - a units mismatch, count mismatches or duplicate events
  - a sample with fewer than 300 events, a zero share outside [0.5, 0.95],
    fewer than 100 positive or negative values, or fewer than 1,000 distinct
    values
  - |x| above 1e5 mm
  - duplicate samples
  - a global sign imbalance outside 45-55%
  - floor or cap violations

## Known caveats

- **Byte-range prefix:** a sample is the complete events inside a fixed
  leading byte range of a job file, not the whole file (10,000 events,
  about 175 MB of gzip, which would mean a 17 GB download for 100 files).
  The event count therefore varies a little per file (425 to 533 in the
  build).
- **MC-generated, not measured:** the accepted LHE and HepMC families set
  that precedent.
- **Prefix checksums:** the prefix bytes have no upstream checksum. Identity
  rests on the pinned full size and ETag, which are checked on every
  response, plus semantic decoding. The sha256 of all 100 prefixes was
  recorded by the first download, re-computed independently, and pinned in
  `selection.tsv`, so later runs reject any changed prefix bytes.
- **Strict v2 (`zlsim.py gate`) on the full build:** verdict STRONG, with
  no redundant series and no clones. Best bruteforce ratio 6.33 (top
  operation `zl.sparse_num`), production gap +0.56%. The nearest feature
  neighbour is `ibc_zmap_f64` (tr_ood and local) at fdist 0.56. Next come
  PPC OASIS deconvolved activity at 0.59/0.61, QuaLiKiz growth rate at 0.65,
  MSL RAD neutral at 0.66, CaloChallenge shower energy at 0.74 and TWINS
  ENA at 0.78. QuaLiKiz is close in compression behaviour (d_bf 0.045) but
  far in features, so it is not a match under the 3% AND 0.05 rule. The
  one-value fill warning (mode share 0.82) is the genuine prompt-vertex
  zeros described above.
