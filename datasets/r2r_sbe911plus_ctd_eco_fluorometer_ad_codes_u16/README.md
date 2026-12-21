# R2R raw SBE 911plus CTD casts: WET Labs ECO-AFL/FL fluorometer A/D codes (uint16)

The native 12-bit A/D code of the chlorophyll-fluorometer channel of Sea-Bird
SBE 911plus CTD systems. It is decoded from the raw 24 Hz `.hex` cast files
that U.S. research vessels deposit with the Rolling Deck to Repository (R2R).
Each sample holds one cast: the code for every scan, in scan order, as
little-endian `uint16`.

## Material

- **Instrument line:** an SBE 9plus underwater unit with an SBE 11plus deck
  unit. Up to eight 0-5 V auxiliary channels are digitised as 12-bit words
  (`V = 5 * (1 - N/4095)`, so the code is inverted: a high code means low
  fluorescence). The recipe keeps only the channel that the cast's own
  `.XMLCON` assigns to a **WET Labs ECO-AFL/FL** fluorometer
  (`FluoroWetlabECO_AFL_FL_Sensor`, SensorID 20). Other fluorometer makes
  (Seapoint, Chelsea, Turner, WETStar, ECO-CDOM) and the other voltage
  channels (oxygen, PAR, transmissometer, altimeter) are different families
  and are excluded.
- **Natural record:** one `.hex` cast file, covering surface soak, downcast
  and upcast at 24 scans/s. Probe casts hold 8,000 to 129,000 scans.
- **Scope:** 31 bags from 17 vessels and 31 cruises, 2011-2026 (Armstrong,
  Endeavor, Falkor, Falkor (too), Healy, Kilo Moana, Oceanus, Okeanos
  Explorer, Point Sur, Revelle, Sally Ride, Savannah, Hugh R. Sharp,
  Sikuliaq, Walton Smith, Thompson, Wecoma). The bags hold 1,639 `.hex`
  files.
- **Realized build (2026-12-21):** 1,382 casts kept from all 31 bags,
  70,858,642 codes, 141,717,284 bytes. Drops: 111 with one code covering 80%
  or more (all of KM2408 except 6 casts, whose channel reads a constant), 58
  with fewer than 8 distinct codes (mostly RR1610), 57 test casts, 22 with
  suppressed frequency channels (FK151121 T15B), 3 byte-identical re-saved
  copies of an earlier cast, and 6 others (no or ambiguous XMLCON, one
  bytes-per-scan mismatch, one short cast, one cast without an ECO-AFL).

## License

The license is set per fileset in each bag's `bag-info.txt`. Only bags that
declare `R2R-License: Creative Commons - Public Domain Mark 1.0` (17 bags) or
a CC0 1.0 dedication (14 bags) are pinned. `download.sh` checks
`bag-info.txt` from a 64 KB range GET before each fetch, and again from the
full bag. Discovery found 651 of the 1,054 readable Globus-hosted SBE 911plus
raw bags under CC BY-NC-SA 3.0 US, and all of them are excluded. Citation:
the fileset DOI `10.7284/<fileset_id>`.

## How the selection was resolved (`discover.sh`, 2026-12-21)

1. The R2R fileset API (`device_type=ctd`) lists 4,024 filesets. 3,685 of
   them are raw SBE 911plus filesets in format 100073.
2. Each `download_url` was resolved without fetching a body:
   - 1,065 redirect (303) to the R2R Globus tarball;
   - 2,155 redirect to NCEI accession HTML pages (skipped);
   - 429 answered 502 persistently (skipped);
   - 36 answered 200 without a redirect (skipped).
3. The 64 KB heads give `bag-info.txt`. 403 bags declare PDM or CC0 and pass
   the model, format, raw-process and identity checks.
4. The prefix of each permissive bag was streamed up to its first `.XMLCON`.
   This was done only where that member ends within the first 5 MB of the
   tar stream, which covers 299 bags. 140 of these have an unsuppressed
   SBE 911plus configuration (5 frequency words, 4 voltage words, no deck-unit
   averaging) with an ECO-AFL/FL voltage sensor.
5. 66 of those bags fall within the 10-150 MB size window (17 vessels). From
   each vessel, sorted by cruise id, the first and last bag were kept (both
   when the vessel has only two). This gives 31 bags and 1,335,690,568 bytes.

`sources.tsv` pins these values for each bag:

- URL and Content-Length
- `Payload-Oxum`
- md5 of `tagmanifest-md5.txt`, which in turn pins `bag-info.txt` and
  `manifest-md5.txt`, and so the md5 of every payload member
- license string

## Decode

The SBE 911plus `.hex` scan layout (Seasoft manual) is:

1. 5 frequency words of 3 bytes each
2. 4 voltage words of 3 bytes each, two 12-bit codes per word
3. optional fields, each present only when its XMLCON flag is set:
   - surface PAR word (3 bytes)
   - NMEA position (7 bytes)
   - NMEA depth (3 bytes)
   - NMEA time (4 bytes)
4. pressure temperature, status and modulo (3 bytes)
5. optional scan time (4 bytes)

For voltage channel `v` (the ECO-AFL sensor's XMLCON index minus 5), the
code is the high 12 bits (when `v` is even) or the low 12 bits (when `v` is
odd) of the 3 bytes at offset `15 + 3*(v//2)`. Each cast's expected
bytes-per-scan is computed from its XMLCON flags and must equal the `.hex`
header's `* Number of Bytes Per Scan`. Every data line must have exactly that
length and contain only hex digits.

Casts are dropped, with the reason recorded in
`filtered/<id>/cast_decisions.tsv`, when:

- the cast's file stem contains `test` (deck tests);
- it has no same-stem `.XMLCON`, or two differing ones;
- it does not use the supported layout;
- the `.XMLCON` lists no ECO-AFL voltage sensor;
- the bytes-per-scan values do not match;
- more than 1% of data lines are malformed;
- it has fewer than 1,000 scans;
- one code covers at least 80% of scans (saturated or unplugged);
- it has fewer than 8 distinct codes (a near-constant dark-count noise
  floor, e.g. 2-4 adjacent codes over a whole cast);
- its code array is byte-identical to an earlier kept cast (re-saved copies
  such as `SKQ2601S_015 (2).hex`); the first in `sources.tsv`/tar order is
  kept.

## Scripts

- `download.sh`: runs the license gate, then a resumable curl
  (`-C -`, stall limits), the exact-size check and full BagIt md5 validation
  (`scripts/download_check.py`).
- `build.sh`: runs `scripts/eco_build.py`. It reads the tarballs as streams
  in two passes (XMLCONs first, then `.hex`). Parsing uses ElementTree and
  `bytes.fromhex`.
- `verify.sh`: runs `scripts/eco_verify.py`, an independent re-derivation
  (regex XMLCON reader, per-scan hex-substring decode). It checks:
  - exact bytes and the kept-cast set and order
  - the index and the manifest totals
  - the floors
  - the 0-4095 range
  - degeneracy and duplicates
- `discover.sh`, `scripts/discover.py`: document how `sources.tsv` was
  resolved. They are not on the build path.

Parser self-tests (2026-12-21, under `/tmp`) all passed:

- A synthetic bag (ECO-AFL on odd voltage channel 3 with SPAR, NMEA position
  and time and scan time appended, plus one malformed line and a `test`
  cast) decoded byte-exact.
- Two real PDM bags (SKQ201804S, TN394; 31 casts, 667,892 scans) built and
  verified.
- A one-byte tamper made verify fail.

## Caveats

- The codes are smooth and highly compressible (probe zlib ratio 4.4-11.6x,
  order-0 entropy 4.0-8.2 bits, delta entropy 1.1-2.2 bits). Some Arctic
  casts sit close to the dark-count ceiling (codes about 4000-4090).
- Discovery screened only the first `.XMLCON` of each bag. Build checks each
  cast's own `.XMLCON`, so casts without an ECO-AFL are dropped there.
