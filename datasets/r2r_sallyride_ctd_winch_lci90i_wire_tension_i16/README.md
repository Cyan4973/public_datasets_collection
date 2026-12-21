# R/V Sally Ride CTD winch wire tension (LCI-90i, 20 Hz), int16

**Status: draft (built).** Realized output: 86 samples (of 105 members;
19 idle logs dropped by the day filter), 142,949,590 int16 values,
285,899,180 bytes; verify.sh re-derived all 86 byte-identically.

## Material

Raw winch telemetry archived by the Rolling Deck to Repository (R2R) program.
On R/V Sally Ride the forward hydro winch, a Markey CAST-6-125 that carries the
CTD rosette, is monitored by an LCI-90i wire-monitoring unit. The SIO logger
writes one file per day (`data/hydro-winch-fwd_YYYYMMDDhhmmss.raw`), and each
line looks like this:

```
1501620579.917 \x1e\x01 01RD,2017-08-01T14:45:04.703,00000078,-0000000,-00011.6,2833\r\n
<host epoch>   <framing> NN RD, winch time, tension lbs, speed m/min, payout m, checksum
```

The checksum is the decimal sum of the bytes from `NN` up to and including the
comma before it. Probes confirmed this on 2000 out of 2000 records.

The recipe keeps only **tension**, one homogeneous int16 stream per daily
file. It is one winch, one load cell, one instrument protocol and one unit.
Speed and payout are not emitted. Payout is used only for the day filter.

Example: SR1712, 2017-08-02 file, 1,713,909 records. It holds six CalCOFI
casts to about 515 m. Tension runs from -189 to 5,125 lbs: about 1,000 to
1,500 lbs at depth, deck-handling peaks of 3,500 to 5,100 lbs, and idle
readings between -190 and +100 lbs (load-cell zero offset and drift).

## Scope

There are six CalCOFI cruises, the CTD-heaviest Sally Ride programme with
about 70 stations per cruise. All use the same `.raw` file era.

| cruise | fileset | gz bytes | members |
|---|---|---|---|
| SR1712 | 133122 | 214,741,520 | 16 |
| SR1717 | 131950 | 224,283,629 | 16 |
| SR2004 | 140107 | 214,047,619 | 15 |
| SR2008 | 140194 | 222,164,420 | 16 |
| SR2105 | 145722 | 275,700,922 | 21 |
| SR2211 | 151205 | 235,280,766 | 21 |

That is 1,386,218,876 bytes downloaded. The bags expand to about 12.7 GB, but
they are streamed and never extracted. `sources.tsv` pins the bags and
`members.tsv` pins all 105 members (path, size, md5 from `file-info.txt`).

**Day filter:** a member is kept if it has at least 1000 valid records and
max |payout| ≥ 100 m. Payout is taken in absolute value because the counter
sometimes counts negative: one SR1712 cast reads -502 m. This filter drops
idle logs (port, transit). The first partial SR1712 file, for example, peaks
at 50.1 m and is dropped. Split logger files (logger restarts in SR2105 and
SR2211) are separate natural records and are filtered individually.
Expected yield is about 3.4 MB of int16 per full day.

Excluded on purpose:
- the `[Aft hydro wire]` and trawl-winch filesets, which use different wire
  and load cell;
- the 2023+ era (`SRxxxx_winch_lci90i_hydro_fwd-YYYY-MM-DD.txt`). It has an
  ISO host-time prefix and LF line endings, and its bags also contain the
  previous cruise's file (for example `SR2313_...` inside the SR2314 bag).
  Restricting to one era avoids any mixing.

## License

Every bag's `bag-info.txt` says
`R2R-License: Creative Commons - Public Domain Mark 1.0`. This was probed for
all six pinned bags, and `download.sh` and `build.sh` re-check it. The
`R2R-DeviceModel` field must start with `Markey CAST-6`: SR1717's bag reads
`Markey CAST-6`, the others `Markey CAST-6-125`. The R2R API labels all six
filesets `Markey CAST-6-125 [CTD]`.

## Scripts

- `download.sh` fetches the six bags with `curl -L -C -` and stall-based
  retry. It checks the exact gz size and runs `gzip -t`. It then runs
  `r2r_winch.py check`, which streams each bag and validates bag-info
  (license, device, cruise, fileset, raw, Payload-Oxum), checks that
  `file-info.txt` matches `members.tsv`, and verifies every data member's
  name pattern, size and md5.
- `build.sh` runs a parser self-test, then streams the bags again (one
  process per cruise). It decodes records with a strict fixed-width regex
  plus the checksum and writes
  `samples/<id>/sallyride_ctd_winch_wire_tension_i16/<cruise>__hydro-winch-fwd_<ts>.i16le.bin`.
  It also writes `filtered/<id>/member_stats.jsonl` (per-member counts,
  dropped records, filter decision) and `index/<id>/samples.jsonl`.
- `verify.sh` re-derives every sample with an independent line-based parser
  (no regex) and requires an identical SHA-256. It checks index fields,
  min/max, the on-disk file set and duplicates, and rejects degenerate
  samples (fewer than 50 distinct values, std < 10, or range < 300 lbs). It
  also checks that every cruise contributes and that the manifest totals
  match.

`discover`: the pinned tables were produced from the R2R API listing
(`/api/fileset/?device_type=winch`) and from 64 KB range reads of each bag
head. The BagIt tag files come first in every tar, so those reads cover them.

## Caveats

- Idle stretches between casts are long, near-constant runs (±3 lb noise,
  slow drift). This is genuine and makes the stream highly compressible.
- Tension is reported with the load-cell zero offset, so idle readings are
  often negative. They are not re-zeroed.
- The winch clock in the records is not UTC. Day files are cut by the
  logger's host clock, so a "day" spans host midnight to midnight.
