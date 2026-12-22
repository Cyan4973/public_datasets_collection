# 1998 World Cup web site access logs: per-request HTTP response size (uint32)

Status: staging draft (author phase, 2026-12-22). Not yet downloaded or built.
The expected numbers below come from the publisher's checklog files and a
5 MB head probe of `wc_day6_1.gz`.

## Source

- Dataset page: <https://ita.ee.lbl.gov/html/contrib/WorldCup.html>, from the
  Internet Traffic Archive at Lawrence Berkeley National Laboratory. The logs
  were contributed by Martin Arlitt (HP Labs).
- Files: <https://ita.ee.lbl.gov/traces/WorldCup/wc_dayX_Y.gz>, 249 files for
  days 1-92 (26 April to 26 July 1998; days 1-4 are empty). HTTP
  Last-Modified is 13-14 Nov 1999 for every file.
- Content: every request made to the 1998 FIFA World Cup web site (33 HTTP
  servers in Paris, Plano, Herndon and Santa Clara), 1,352,804,107 requests in
  all. The site's Common Log Format logs were converted by HP Labs to fixed
  20-byte big-endian records:

  ```c
  struct request {
    uint32_t timestamp;   /* seconds since the Epoch, GMT */
    uint32_t clientID;    /* anonymized client (IP) id */
    uint32_t objectID;    /* anonymized URL id */
    uint32_t size;        /* the number of bytes in the response */
    uint8_t  method, status, type, server;
  };
  ```

  The servers' logs are merged and sorted by timestamp (1 s resolution). One
  file covers one day, 0:00:00 to 23:59:59 Paris local time. Days that would
  exceed 50 MB gzipped are split into 7,000,000-request subintervals
  (`_1`, `_2`, ...).
- `NO_SIZE`: the publisher's tools define `#define NO_SIZE 0xffffffff`
  (`src/definitions.h`). It marks a response with no logged size, which
  `recreate` prints as `-` in Common Log Format, and `checklog` leaves it out
  of Total Bytes and Min/Max Size.

## License and rights

The data grant on the dataset page (quoted unmodified):

> You have permission to use and redistribute these access logs freely,
> as long as this Copyright and Disclaimer is distributed unmodified.
> If you publish any results based on these access logs, please send us
> a copy of this publication (in electronic or print form) and give the
> following reference or attribution in your publication:
> M. Arlitt and T. Jin, "1998 World Cup Web Site Access Logs",
> August 1998.  Available at http://www.acm.org/sigcomm/ITA/.

Attribution: **M. Arlitt and T. Jin, "1998 World Cup Web Site Access Logs",
August 1998.** Available at http://www.acm.org/sigcomm/ITA/ (now hosted at
<https://ita.ee.lbl.gov/html/contrib/WorldCup.html>).

The page's "Restrictions" section, the Copyright and Disclaimer, is
reproduced unmodified below as the grant requires:

```text
           Copyright (C) 1997, 1998, 1999 Hewlett-Packard Company
                         ALL RIGHTS RESERVED.

  The enclosed software and documentation includes copyrighted works
  of Hewlett-Packard Co. For as long as you comply with the following
  limitations, you are hereby authorized to (i) use, reproduce, and
  modify the software and documentation, and to (ii) distribute the
  software and documentation, including modifications, for
  non-commercial purposes only.

  1.  The enclosed software and documentation is made available at no
      charge in order to advance the general development of
      the Internet, the World-Wide Web, and Electronic Commerce.

  2.  You may not delete any copyright notices contained in the
      software or documentation. All hard copies, and copies in
      source code or object code form, of the software or
      documentation (including modifications) must contain at least
      one of the copyright notices.

  3.  The enclosed software and documentation has not been subjected
      to testing and quality control and is not a Hewlett-Packard Co.
      product. At a future time, Hewlett-Packard Co. may or may not
      offer a version of the software and documentation as a product.

  4.  THE SOFTWARE AND DOCUMENTATION IS PROVIDED "AS IS".
      HEWLETT-PACKARD COMPANY DOES NOT WARRANT THAT THE USE,
      REPRODUCTION, MODIFICATION OR DISTRIBUTION OF THE SOFTWARE OR
      DOCUMENTATION WILL NOT INFRINGE A THIRD PARTY'S INTELLECTUAL
      PROPERTY RIGHTS. HP DOES NOT WARRANT THAT THE SOFTWARE OR
      DOCUMENTATION IS ERROR FREE. HP DISCLAIMS ALL WARRANTIES,
      EXPRESS AND IMPLIED, WITH REGARD TO THE SOFTWARE AND THE
      DOCUMENTATION. HP SPECIFICALLY DISCLAIMS ALL WARRANTIES OF
      MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE.

  5.  HEWLETT-PACKARD COMPANY WILL NOT IN ANY EVENT BE LIABLE FOR ANY
      DIRECT, INDIRECT, SPECIAL, INCIDENTAL OR CONSEQUENTIAL DAMAGES
      (INCLUDING LOST PROFITS) RELATED TO ANY USE, REPRODUCTION,
      MODIFICATION, OR DISTRIBUTION OF THE SOFTWARE OR DOCUMENTATION.
```

How the two texts relate: the "non-commercial purposes only" restriction
covers "the enclosed software and documentation". That means the
`WorldCup_tools.tar.gz` archive, with the `read`, `checklog` and `recreate`
tools, their README and the `object_mappings` file. The access logs have their
own grant, quoted above: free use and redistribution, on condition that the
notice is kept unmodified and the attribution given. This recipe does not
download, use or redistribute the tools. It records only numbers from the
publisher's checklog output files (`check/wc_dayX_1.check`: Total Requests,
Total Bytes, Min/Max Size, Min/Max Time) in `scripts/reference_checks.tsv`,
as validation constants. Those files were read once during the author-phase
probe.
`download.sh` re-fetches the dataset page on every run and fails if the grant
sentence or the attribution is gone.

Privacy: the publisher replaced client IP addresses with integer IDs and
keeps the mapping private. This recipe emits only the response-size field,
with no client, object, method, status, type or server field.

## What is collected

One primary series, `response_size_u32`: the `size` field of every request,
stored as raw little-endian uint32, in file order. The publisher sorted each
file by timestamp; requests in the same second keep the publisher's order.

- Natural record: one complete Paris-local day of the site's merged access
  log, which is one published file `wc_dayX_1.gz`. Each file becomes one
  sample, with no concatenation and no splitting.
- Included days: the 46 days the publisher ships as a single file, i.e.
  complete days: 6-37 (1 May to 1 June 1998), 42-43 (6-7 June 1998, just
  before the opening match) and 81-92 (15-26 July 1998, after the final).
- Excluded:
  - days 1-4: empty files.
  - day 5: 325 requests from the last 30 minutes of 30 April, when logging
    started, so a partial day.
  - days 38-41 and 44-80, the tournament peak: the publisher split each of
    these days into 2-11 subintervals of 7,000,000 requests. A subinterval is
    a size cut, not a natural record. Rebuilding whole days would need
    concatenation, and the largest peak day (day 66, 11
    files) reaches about 70-77M requests (about 300 MB as u32).

  So the collection covers the site's pre-tournament build-up and
  post-tournament tail, not its match-day peak. The 46 days are one site, one
  logging pipeline and one quantity. They differ in traffic volume
  (755,705 to 6,326,015 requests per day) and in object mix.
- Missing values: `NO_SIZE` (0xFFFFFFFF) is kept as the native sentinel and
  counted per sample (`no_size_count` in the index). No record is dropped.
  Both build and verify exclude `NO_SIZE` only when comparing with the
  publisher's Total Bytes and Min/Max Size, as `checklog` does.
- Not emitted: the timestamp, a non-decreasing seconds counter that would
  be a weak, near-proxy series. It is used only to check sort order and the
  publisher's min/max. clientID and objectID are anonymized IDs.
  method/status/type/server are small code bytes.

## Expected scope (from the publisher's checklog values)

- 46 samples, 120,861,606 values, 483,446,424 bytes. Samples range from
  755,705 values (day 7) to 6,326,015 values (day 81); the median is about
  2.24M values.
- Download: 46 files, 752,464,574 bytes, plus the 33 KB dataset page.

## Width honesty

The source field is a native `uint32_t`, stored unchanged. The publisher's
maximum real size is 2,891,887 bytes (22 bits) on every included day.
`NO_SIZE` uses the full 32-bit word. Most values are still small. In the
day-6 head probe (887,994 records): 4.7% NO_SIZE, 8.3% zero, 4,495
distinct values, top values 0, NO_SIZE, 42, 914, 8712, 169, and **only 0.29%
of non-NO_SIZE values above 65535**. Per-sample `gt_u16_count`,
`gt_u16_share_excl_no_size` and `gt_u24_count` are in the index. Realized
over the 46 samples: 0.18%–0.44% of non-NO_SIZE values per sample exceed
65535 (337,890 of 120,861,606 values overall), none exceeds 2^24-1, NO_SIZE
is 2.9%–17.4% of each sample (10.2% overall), zeros are 0.5%–12.8%, and
each sample has 3,960–10,588 distinct values. A u16 store is not possible
(values reach 2.9M, plus the sentinel). The upper bytes are mostly zero,
which is a real property of this material.

## Conversion

`build.sh` → `scripts/build_days.py`: `gzip.open` → `array('I')` →
byteswap from big-endian → `words[3::5]`, the size field. The output is
written as LE uint32 in file order. The script checks the publisher's
checklog numbers exactly for each file: record count, sum of non-NO_SIZE
sizes, min/max size, min/max time, and that timestamps never decrease. It
then writes `samples/<id>/response_size_u32/wc_day<X>_1.u32` and
`index/<id>/samples.jsonl`.

`verify.sh` → `scripts/verify_days.py` re-derives each sample along a
separate path: raw `zlib.decompressobj(31)`, aware of multiple gzip members
and failing on truncation, then `struct.iter_unpack('>IIIIBBBB')`, then
`struct.pack('<I…')`. It requires:
- byte equality with each sample;
- the publisher numbers again, and every index field;
- no stray files;
- at least 100 distinct values, a modal share below 50%, a NO_SIZE share
  below 50%, and at least one value above 65535, per sample;
- the floors, the 1 GB cap, and the manifest totals.

## Download integrity

The publisher posts no checksums. Each file is pinned by Content-Length.
`gzip -t` must pass, the gzip ISIZE trailer must equal 20 × the publisher's
Total Requests (all included files are under 4 GiB uncompressed), and the
first 1,000 records must decode as sorted requests inside the publisher's
time window. The observed sha256 values go to `SHA256SUMS.observed`, which
build and verify re-check. The strongest content pin is the exact
reproduction of the publisher's per-file checklog statistics, which build
and verify both require.

## Self-tests (author phase, /tmp only)

- A synthetic two-member gzip of 5,000 records, with NO_SIZE, zeros and
  values above 2^16: build output is byte-exact, and verify passes.
- The publisher's 1,000-request `test_log.gz`: both parsers reproduce its
  checklog values (1,000 requests, 5,410,216 bytes, max size 60,349, time
  893971817..893973655).
- A truncated gzip is rejected by verify. `gzip -t` and the ISIZE helper
  reject wrong inputs.
