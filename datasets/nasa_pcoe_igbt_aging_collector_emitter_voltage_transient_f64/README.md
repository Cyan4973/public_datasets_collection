# NASA PCoE IGBT Accelerated Aging: Collector-Emitter Voltage Transients (float64)

Oscilloscope switching transients of IRG4BC30K insulated-gate bipolar
transistors aged by thermal overstress with a square-wave gate signal, from
the NASA Ames Prognostics Center of Excellence (PCoE) "IGBT Accelerated Aging"
data set on data.nasa.gov (U.S. Government Works).

## Source

- Landing page: <https://data.nasa.gov/dataset/insulated-gate-bipolar-transistor-igbt-accelerated-aging>
  (DCAT `license` = `https://www.usa.gov/government-works`, publisher PCoE,
  accessLevel public, identifier `https://data.nasa.gov/api/views/7wwx-fk77`).
- Archive: `https://data.nasa.gov/docs/legacy/IGBTAgingData_04022009.zip`,
  240,501,751 bytes, MD5 `15738d57066f22be0e511a8aebafd15e` (single-part S3
  ETag). The URL 302s to a presigned S3 URL that expires after about an hour,
  and data.nasa.gov often answers 503, so `download.sh` loops curl with `-C -`
  from the data.nasa.gov URL every time.
- Citation: J. Celaya, P. Wysocki, K. Goebel, "IGBT Accelerated Aging Data
  Set", NASA Prognostics Data Repository, NASA Ames Research Center.

## Material

Each aging MAT file holds one struct `measurement` with fields
`pwmTempControllerState`, `transient` (1xN struct array) and `steadyState`.
Every `transient(k)` has `date`, `timeEpoch`, `timeDomain` and
`frequencyDomain`; `timeDomain` holds `dt` and four 1x125000 miDOUBLE channels
(`gateSignalVoltage`, `gateEmitterVoltage`, `collectorEmitterVoltage`,
`collectorEmitterCurrentSignal`). Almost every capture (677 of 694) is
125,000 points at dt = 16 ns, i.e. 2 ms, or two periods of the 1 kHz, 40 %
duty PWM gate signal; captures repeat as the supply steps
from 2.5 V to 6 V with the temperature setpoint.

Only `collectorEmitterVoltage` is emitted: one homogeneous quantity, one
device type, one rig and one capture format. The gate channels are
near-constant square waves and the current channel is a different quantity,
so they are not emitted as siblings.

Used members (Devices 2-5, square-signal aging folder): `Device2 1`,
`Device2b 1`, `Device2check 1`, `Device3 1`, `Device3b 1`, `Device3check 1`,
`Device4 1`, `Device4b 1`, `Device5 1`, `Device5check 1`. Realized
transient counts: 110, 65, 2, 99, 53, 2, 108, 147, 106, 2 (694 in total).
The check runs use the same rig and supply settings (2.5 V) as the first aging
steps.

Excluded: the DC-gate file `20080429T135531.mat` (different gate regime); the
`april22nd-23rdIgbtIRCG40BC30kd-A17.mat` file (different device lot and
100k-point captures); and the SMU CSV curves (a different instrument).

## Selection and conversion

- shape 1x125000, real miDOUBLE storage, `timeDomain.dt == 1.6e-08` exactly.
  The dominant time base is used; 15 captures at 8 ns (mostly the first
  capture of a run) and 2 at 4 ns are excluded.
- all values finite (otherwise the whole capture is excluded)
- non-degenerate: at least 8 distinct values and a most-common value share of
  at most 0.90. This drops the 14 constant captures at the end of `Device2b 1`
  (the device had failed). Late-aging captures with 9-15 levels are kept,
  because they lie on the same continuum as the rest and dropping them would
  bias the set toward healthy devices.
- not byte-identical to an earlier kept capture: near the end of
  `Device2 1`, `Device3 1`, `Device4 1` and `Device5 1` the source repeats one
  scope buffer 1-4 times. The first copy is kept; 16 repeats are dropped.

Realized: 647 samples (Device 2: 152, Device 3: 146, Device 4: 250,
Device 5: 99), 647,000,000 bytes, 80,875,000 values; values span
1.17-7.52 V, with 9-95 distinct levels per capture.

Each selected array's 1,000,000-byte little-endian float64 payload is copied
unchanged to
`samples/<id>/igbt_collector_emitter_voltage_f64/<member>_transient<NNN>.bin`.
The values sit on a per-capture scope ADC affine lattice (step 0.0156-0.156 V)
computed in double precision, with 10-decimal artifacts such as
`1.2190001663999999`. None of the sampled values are float32-exact, so float64
is the native width and not a widening. Each capture uses few distinct levels,
so the stream is highly compressible: low-entropy but genuine measurement
material.

## Scripts

- `download.sh`: landing-page license check, resumable archive download,
  size/MD5 check, then `igbt_transients.py validate-zip` (258 entries; the
  ten pinned members are checked for size and CRC32 and must carry a MAT v5
  'IM' header).
- `build.sh`: `scripts/igbt_transients.py build` streams each member out of
  the zip and inflates the miCOMPRESSED variable incrementally
  (`scripts/matv5.py`). It writes the samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`
  (per-member counts and exclusion reasons).
- `verify.sh`: re-derives the selection from the archive and byte-compares
  every sample. It re-checks finiteness and non-degeneracy on the stored
  bytes, rejects duplicates, and checks the floors, the 1 GB cap and the
  manifest totals.
- `scripts/selftest_matv5.py`: synthetic MAT v5 round-trip test (small-element
  packing, padding, compressed and plain variables, compact integer storage,
  truncation, and every exclusion reason). Run it from a scratch directory.
