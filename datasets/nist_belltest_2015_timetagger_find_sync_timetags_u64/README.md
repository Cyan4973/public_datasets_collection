# NIST 2015 Loophole-Free Bell Test: time-tagger find_sync event timetags (uint64)

Native little-endian `uint64` event timetags from the custom FPGA time taggers
at the Alice (T1) and Bob (T2) stations of the NIST loophole-free Bell test
(L. K. Shalm et al., *Phys. Rev. Lett.* 115, 250402, 2015). There is one sample
per **find_sync run per station**. Each sample is the complete stream of events
the tagger logged in that run, in stored (time) order.

**These are clock-alignment calibration runs, not Bell-trial data.**
A `find_sync` run is a ~2 s capture that the DAQ client
(`bell_client/client_twottag_find_sync.py`) recorded on both stations to align
Alice's and Bob's timetags to the shared 100 kHz laser sync and the GPS
pulse-per-second before the Bell trials. The pockels-cell Bell-trial runs
(0.26–2.0 GB zips, some multi-part `.z01`) are deliberately not fetched.

## Source

- Bucket: `https://nist-belltestdata.s3.amazonaws.com/belldata/rawdata_from_servers/{alice,bob}/2015_09_1{8,9}/`
  (anonymous, public; listed 2026-12-16, 110 objects, 85 `*_find_sync.*.dat.zip`).
- Landing page: https://www.nist.gov/pml/applied-physics-division/bell-test-research-software-and-data
- 77 objects are pinned in `sources.tsv` by key, exact size and MD5. All objects are
  single-part, so the MD5 is also the S3 ETag. Total download: 142,929,407 B.

### Selection (`discover.sh` → `scripts/discover.py`, run once at authoring)

Of the 85 find_sync keys:

| excluded | reason |
|---|---|
| alice 16_33, 16_34, 16_35; bob 16_20 | 198-byte stubs with an empty member |
| bob/2015_09_19/01_02_find_sync.**T1**.dat.zip | byte-identical copy (same ETag) of the alice T1 file, misfiled under bob |
| alice 18_32, bob 18_32 | no sync channel: detector-only, 2.8k / 1.0k events |
| bob 16_21 | sync channel only, no detector or setting events |

The 77 kept runs (38 alice, 39 bob) all have the standard find_sync channel
mix: 100 kHz sync on channel 6 (~50%), setting signals on channels 2 and 4,
detector clicks on channel 0 (from ~1% to ~30% of events, depending on
alignment), and 1–3 GPS PPS events on channel 5. Realized output (build
2026-12-16): 31,813,874 events in total, 254,510,992 B primary (uint64) plus
31,813,874 B auxiliary (uint8). Per run: median 408,373 events, range
260,757–588,555. 171 channel-64 marker records were removed.

## Record format

The format was confirmed from the published DAQ code (`belldata/code/daq/bell_server.zip`,
`bell_server/ttag_stream.py`, `TTagLogging.run`) and from
`belldata/code/analysis/DataProcessingDescription.pdf`
("8 byte channel, 8 byte timetag, 8 byte transfer number"):

- each zip holds one deflated member `<HH_MM>_find_sync.T<n>.dat`. The archive
  starts with the Info-ZIP split-archive marker `PK\x07\x08`, and central-directory
  offsets are absolute.
- the member is a sequence of transfer blocks. Each block is N records of
  `<QQQ>` = (channel, timetag, transfer number), written with
  `numpy.ndarray.T.tofile` on the DAQ host. **Every** block is followed by one
  marker record `(64, YYYYMMDDhhmmss, transfer number)` holding the host's GPS
  wall-clock time. A run therefore has 2–3 markers, the last one at the end of
  the file. These markers are the "trailer" the card mentions, and they are not
  limited to the end.
- the tick is 78.125 ps (12.8 GHz): consecutive GPS PPS events are
  12,800,025,8xx ticks apart, and sync pulses about 129,040 ticks apart.
- the counter runs from the tagger's last reset. Absolute values range over
  ~1.1e12 to ~2.6e15 ticks (40–52 bits), with a different offset for every run.
  Samples are therefore not near-duplicates of each other.

## Conversion

- `timetag_u64` (**primary**): word 1 of every record whose channel is not 64,
  written in stored order as LE uint64, bit-exact. There is no offset removal,
  no delay correction, no sorting, and no split by channel. Alice and Bob share
  one series: the taggers are identical instruments with the same tick unit
  and the same logging software. The station is recorded in the index.
- `channel_u8` (**auxiliary**): word 0 of the same records (values 0..7),
  narrowed losslessly to uint8, so the primary stream can be demultiplexed.
  It does not count toward floors.
- The transfer-number word is not emitted. The marker stamps are kept as index
  metadata (`wallclock_stamps`, `marker_records`).

Build and verify count backward steps and equal consecutive timetags,
tolerate at most 10 backward steps per run, and record both counts in the
index (`backsteps`, `max_backstep_ticks`, `equal_steps`). The realized build
found two irregularities. Both are kept as stored:

- **bob 2015_09_18 02_24, 1 backward step.** At event 480,059 of 534,125,
  in the middle of transfer block 2 and not at a block boundary, the counter
  jumps from 1,036,618,221,753,447 down to 622,258,516,842,296, a step of
  -414,359,704,911,151 ticks. After the jump the stream is monotone again,
  with the normal sync and setting spacing (sync about 128,7xx ticks apart,
  setting edges 351–365 ticks after the sync). This looks like a
  time-tagger counter jump. It is not repaired or split.
- **alice 2015_09_18 02_24, 29,010 equal consecutive timetags.** 29,009 of
  them are a sync event (channel 6) and a setting event (channel 2) stamped
  with the same tick, and 1 is a sync and a detector click (channel 0). In
  that run the setting edge coincided with the sync within one tick. All
  other runs have 0–1 equal steps.

## Scripts

- `download.sh`: liveness check, fetch of the license page (with a grant-sentence
  check), resumable curl per pinned key, then `scripts/validate_download.py`
  (size, MD5, member name, CRC-32, `len % 24 == 0`, valid trailing marker).
- `build.sh`: `scripts/build_timetags.py` (zipfile plus `array('Q')` strided
  views) checks the block and marker structure and the channel mix, then
  writes the samples, `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_timetags.py` is an independent re-decode. It has
  its own ZIP header parser and uses zlib raw inflate with CRC-32 and
  `struct.iter_unpack`. It checks byte equality, every index statistic, the
  inventory, manifest totals, floors and degeneracy.
- `discover.sh`: documents how `sources.tsv` was resolved. It is not part of
  the download or build path.

## License, attribution and modification notice

Source of the data: **National Institute of Standards and Technology (NIST)**.
NIST employee contributions are not subject to copyright protection within the
United States (17 U.S.C. §105). They may be subject to foreign copyright.
Cite: L. K. Shalm et al., "Strong Loophole-Free Test of Local Realism",
Phys. Rev. Lett. 115, 250402 (2015), doi:10.1103/PhysRevLett.115.250402. The
data is NIST, *Bell Test Research Software and Data* (belltestdata), accessed
2026-12-16.

NIST notice, reproduced intact as the notice requires (from the landing page,
read 2026-12-16):

> This research software and data ("belltestdata") are provided by NIST as a
> public service. You may use, copy and distribute copies of the software and
> data in any medium, provided that you keep intact this entire notice. You may
> improve, modify and create derivative works of the software or data or any
> portion of the software or data, and you may copy and distribute such
> modifications or works. Modified works should carry a notice stating that you
> changed the software or data and should note the date and nature of any such
> change. Please explicitly acknowledge the National Institute of Standards and
> Technology as the source of the software or data.
>
> The software/data is expressly provided "AS IS." NIST MAKES NO WARRANTY OF ANY
> KIND, EXPRESS, IMPLIED, IN FACT OR ARISING BY OPERATION OF LAW, INCLUDING,
> WITHOUT LIMITATION, THE IMPLIED WARRANTY OF MERCHANTABILITY, FITNESS FOR A
> PARTICULAR PURPOSE, NON-INFRINGEMENT AND DATA ACCURACY. NIST NEITHER
> REPRESENTS NOR WARRANTS THAT THE OPERATION OF THE SOFTWARE/DATA WILL BE
> UNINTERRUPTED OR ERROR-FREE, OR THAT ANY DEFECTS WILL BE CORRECTED. NIST DOES
> NOT WARRANT OR MAKE ANY REPRESENTATIONS REGARDING THE USE OF THE SOFTWARE/DATA
> OR THE RESULTS THEREOF, INCLUDING BUT NOT LIMITED TO THE CORRECTNESS,
> ACCURACY, RELIABILITY, OR USEFULNESS OF THE SOFTWARE/DATA.
>
> You are solely responsible for determining the appropriateness of using and
> distributing the software or data and you assume all risks associated with
> its use, including but not limited to the risks and costs of program errors,
> compliance with applicable laws, damage to or loss of data, programs or
> equipment, and the unavailability or interruption of operation. This software
> or data is not intended to be used in any situation where a failure could
> cause risk of injury or damage to property. NIST shall not be liable for any
> damage that may result from errors or omissions in the software or data. The
> software, data, and documentation were developed by NIST employees. NIST
> employee contributions are not subject to copyright protection within the
> United States.
>
> Product Disclaimer: Certain trade names and company products are mentioned in
> the data and software to specify adequately the computer products and
> equipment needed to use this software. In no case does such identification
> imply endorsement by the National Institute of Standards and Technology of
> these computer products and equipment, nor does it imply that the products
> are necessarily the best available for the purpose.

**Modification notice (required by the NIST notice).** On 2026-12-16 this recipe
changed the NIST belltestdata `find_sync` raw files as follows. It extracted each
`.dat` from its zip. It removed the channel-64 host wall-clock marker records.
It split the remaining 24-byte records into two separate arrays: the timetag
word (unchanged uint64) and the channel word (narrowed from uint64 to uint8). It
dropped the transfer-number word. No timetag value was altered, reordered or
corrected.
