# NOAA WCSD Saildrone 2019 EK80 WBT Mini 38 kHz Complex Echo Samples (float32)

Native little-endian float32 complex (I/Q) receiver samples from the 38 kHz
split-beam channel of the Simrad WBT Mini wideband transceivers on Saildrone
USVs SD1045 and SD1046. The drones sailed in the NOAA SWFSC Summer 2019
California Current Ecosystem Survey (1907RL). The source is the NOAA NCEI
Water-Column Sonar Data Archive, public bucket `s3://noaa-wcsd-pds`. Each
sample is one active ping: the complete RAW3 complex payload, 5750 range
samples x 3 transducer sectors x (re, im) = 34,500 float32 (138,000 bytes),
copied unchanged.

## Source and license

- Listings: `https://noaa-wcsd-pds.s3.amazonaws.com/?list-type=2&prefix=data/raw/Reuben_Lasker/SD1045-2019-06/`
  (670 hourly `.raw` files, 2019-07-09 to 2019-08-06) and the same for
  `SD1046-2019-06` (852 files, 2019-07-09 to 2019-08-12). Files are about
  240 MB each. Objects were last modified 2026-08-10 and 2026-08-17.
- License: the AWS Open Data registry entry
  (`awslabs/open-data-registry/datasets/ncei-wcsd-archive.yaml`, re-read
  2026-11-30) says: "The data may be used and redistributed for free but is
  not intended for legal use, since it may contain inaccuracies. Neither the
  data Creator, NOAA, the United States Government, ... makes any warranty".
  This is U.S. Government (NOAA SWFSC) data, under the same bucket-wide terms
  as the accepted `noaa_wcsd_em302_water_column_i8`.
- Citation: DOIs 10.25921/yx41-d114 (SD1045) and 10.25921/bs2z-2040
  (SD1046), as given in the per-drone READMEs that `download.sh` fetches and
  pins by MD5.

## Bounded subset

There are 64 hourly files: 29 from SD1045 and 35 from SD1046, one per drone
and survey day. The start hour rotates as `(7*day + 11*drone) mod 24`, so the
picks cover all 24 hours of the diel cycle (day and night scattering layers).
`scripts/discover.py` derives the table from the listings, and `FILES` in
`scripts/ek80_raw.py` pins it (name, full size, ETag). Only the first
4 MiB of each file is fetched (268 MB in total), with
`Range: bytes=0-4194303` and `If-Match: "<etag>"`, so a changed object fails
with HTTP 412 rather than serving different bytes. Each prefix holds about
25 ping pairs. The first ~3 are passive and dropped, so each file yields
about 22 accepted pings, roughly the first minute of its hour. Expected
output: about 1,408 pings, about 194 MB.

Saildrone **SD1047** is excluded on purpose. Its 38 kHz channel was logged
with 3451 range samples, not 5750, in all 40 SD1047 files probed (one every
~40 files, 2019-06-20 to 2019-08-23). That is a different range window, and
including it would mix record lengths.

## Decode

An EK80 `.raw` file is a stream of datagrams: `int32 L`, then
`char[4] type` and a `uint64` NT time (100 ns since 1601), then the body,
then `int32 L` again. The walker requires every complete datagram to have
matching lengths and an `[A-Z]{3}[0-9]` type. The incomplete datagram at the
end of each prefix is dropped.

- The first datagram must be the `XML0` Configuration with
  `ApplicationName="EKauto"` and `FileFormatVersion="1.20"`. The probed files
  run EKauto 3.5.0. It must contain exactly one channel whose transducer has
  Frequency 38000 and BeamType 17 (split beam), here
  `EKA <serial>-07 ES38-18|200-18C`. The WBT Mini serials are 266969 (SD1045)
  and 266960 (SD1046).
- `XML0` Parameter datagrams give the per-ping settings of each channel. The
  one with the same timestamp as the RAW3 is used.
- RAW3 body: `char[128] ChannelID`, `uint16 datatype`, `char[2] spare`,
  `int32 offset`, `int32 count`, then the samples. Datatype `0x308` means
  bit 3 (complex float32) with 3 complex values per range sample, giving
  `count x 3 x complex64`. The body length must equal `140 + count*24`.
  Otherwise the decode fails.

A ping is accepted only if its Parameter has ChannelMode=0 (active),
PulseForm=0 (CW), Frequency=38000, PulseDuration=0.001024,
SampleInterval=0.0002346867, TransmitPower=500 and Slope=0.102796055, and
its RAW3 has datatype 0x308, offset 0 and count 5750. Every ping is checked,
not one per file. The 200 kHz single-beam channel (`-08`, datatype 0x108,
3451 samples) is ignored. FIL1 filter datagrams are skipped.

Element order in a sample is the source interleave: range sample (slowest),
then sector 1..3, then re/im (fastest). Shape `[5750, 3, 2]`.

## Policies

- Passive pings (ChannelMode=1, listen-only noise records, about 3 at the
  start of each file) are dropped and counted. The same goes for
  parameter-mismatched, layout-mismatched and parameter-less pings.
- A ping with any NaN, Inf or exact 0.0 is dropped and counted. So is a ping
  whose first 50 range samples carry less than 30 dB more mean power than its
  last 500. This is only a degenerate-ping guard: real active pings show about
  155 dB and passive pings about 90 dB. More than 5% of such drops in a file,
  or fewer than 5 accepted pings in a file, is fatal.
- Framing errors, inconsistent RAW3 lengths, decreasing timestamps and
  duplicate payloads are fatal.
- Per-file counters are written to
  `filtered/<id>/ingest_stats.json`.

## Character of the material

In the probed active pings, sample values reach about ±180 in the transmit
pulse leakage (first ~50 range samples). They then decay through volume
backscatter (1e-1 to 1e-4 over the first few hundred samples) to a receiver
noise floor near 1e-6 (median |x| ≈ 7e-7, min |x| ≈ 7e-9), with random
signs. That is about 10 orders of magnitude within each record. The nearest
local families are detected or reduced echosounder quantities: EK60 power
i16 and angles i8 (`zenodo_polarfront_ek60_*`), EM302 water-column amplitude
i8 (`noaa_wcsd_em302_water_column_i8`) and imaging-sonar u8. None of them is
raw complex echosounder samples. The 32-bit complex I/Q families (LoRa
chirps, SAR SLC speckle) are stationary-envelope signals. The far-range noise
tail here is near-Gaussian I/Q, though, so some byte-level similarity to
those families is possible.

## Files

- `download.sh`: listing check, README pins, conditional range GETs and
  per-prefix validation (`ek80_raw.py check`). It also records
  `prefix_sha256.tsv`.
- `build.sh`: self-test, then `ek80_raw.py build`.
- `verify.sh`: prefix sha256 re-check, then `verify_ek80.py`, an independent
  walker that re-derives every ping and compares bytes, index, stats and
  manifest totals.
- `scripts/discover.py`: the deterministic file-selection rule.
- `ek80_raw.py selftest` decodes a synthetic EK80 buffer covering every drop
  path, a truncated tail and a corrupted trailer.
