# ITA WorldCup98 HTTP response size uint32 development

## Outcome

Accepted `ita_worldcup98_http_response_size_bytes_u32` from the Internet
Traffic Archive (LBNL) hosting of the 1998 World Cup web site access logs
(M. Arlitt and T. Jin, HP Labs).

The recipe emits the per-request HTTP response size in bytes: the native
`uint32_t size` field of the publisher's 20-byte binary request record. There
is one sample per complete Paris-local day. This is the corpus's first
web-server access-log family. The nearest local material comes from other
systems traces: Azure Functions blob object sizes, CacheLib Tectonic block-IO
sizes, Twemcache key sizes (u8) and Wikimedia CDN time-to-first-byte (a
latency, not a size). Strict v2 measured it STRONG: the nearest family is
`tr_ood:sdo_aia_synoptic_stored_pixels_i32` at fdist 0.294, and the production
transformer gap is -21.45%.

## Source and rights

- Source: <https://ita.ee.lbl.gov/traces/WorldCup/wc_dayX_1.gz>, unchanged
  since 13-14 Nov 1999 (HTTP Last-Modified). The publisher posts no checksums.
- Inputs: 46 files, 752,464,574 bytes. Each is pinned by Content-Length,
  `gzip -t`, gzip ISIZE = 20 × the publisher's Total Requests, and the observed
  sha256 list (`SHA256SUMS.observed`, re-checked by build and verify).
- Content pin: build and verify both reproduce the publisher's per-file
  `checklog` statistics exactly: Total Requests, Total Bytes, Min/Max Size,
  Min/Max Time.
- Data grant (dataset page): "You have permission to use and redistribute
  these access logs freely, as long as this Copyright and Disclaimer is
  distributed unmodified", with the attribution M. Arlitt and T. Jin, "1998
  World Cup Web Site Access Logs", August 1998.
- Archive-wide terms (ita.ee.lbl.gov index): "Traces contributed to the
  archive have no restrictions as to what use may be made of them ... Traces
  may however have restrictions on redistribution"; "Software contributed to
  the archive is in general copyrighted."
- The HP "Restrictions" block ("non-commercial purposes only") applies to
  "the enclosed software and documentation", i.e. `WorldCup_tools.tar.gz`. The
  recipe does not download, use or redistribute the tools. The README
  reproduces the Copyright and Disclaimer unmodified, as the grant requires.
- Privacy: the publisher anonymized client IPs into integer IDs. Only the size
  field is emitted.

## Shape and conversion

- Natural record: one published file `wc_dayX_1.gz`, which is one complete
  Paris-local day (0:00:00-23:59:59) of the merged, timestamp-sorted log of
  the site's 33 servers.
- Included: days 6-37, 42, 43 and 81-92, i.e. every day the publisher ships as
  a single file.
- Excluded:
  - days 1-4: empty files.
  - day 5: 325 requests, a partial day.
  - days 38-41 and 44-80, the tournament peak: the publisher split each into
    2-11 cuts of 7,000,000 requests. Reassembling them would exceed the 1 GB
    cap.
- Conversion: gunzip, split into 20-byte big-endian records, read bytes
  12-15, write as little-endian uint32 in file order. Nothing is filtered or
  dropped.
- NO_SIZE (0xFFFFFFFF, the publisher's `#define NO_SIZE`, printed as `-` in
  CLF) is kept as the native sentinel. It is excluded only when comparing with
  the checklog numbers, which exclude it the same way.
- Not emitted: timestamp (used only for order and window checks), clientID,
  objectID, and the method/status/type/server code bytes.

## Accepted output

- Primary samples: 46
- Primary values: 120,861,606
- Primary bytes: 483,446,424
- Minimum sample: 755,705 values (day 7)
- Median sample: 2,244,321.5 values
- Maximum sample: 6,326,015 values (day 81)
- Real size range: 0..2,891,887 bytes (the max is the same on every day)
- Values above 65535: 337,890 overall (0.18-0.44% of non-NO_SIZE values per
  sample); none above 2^24-1
- NO_SIZE share per sample: 2.9-17.4% (12,301,947 overall, 10.2%)
- Zero share per sample: 0.5-12.8%
- Distinct values per sample: 3,960-10,588; maximum modal share 17.4%

Width note: the field is natively uint32. Real values exceed the u16 range but
occupy at most 22 bits, so the top byte is only ever 0 or 0xFF (the
sentinel). The README and manifest state this explicitly.

## Judge checks

- `python3 tools/autocollect/gate.py staging/ita_worldcup98_http_response_size_bytes_u32`:
  PASS, no warnings.
- Ran `bash staging/.../verify.sh` myself: exit 0 in 37 s. All 46 samples
  were byte-equal to the zlib + struct re-derivation, and the checklog stats,
  index fields, stray-file check and manifest totals all passed.
- `build.sh` checks sha256 and runs a local-only Python build. It makes no
  network calls and contains no credentials.
- Third independent decode (`gzip.decompress` + `struct.unpack_from('>I',
  raw, 20*i+12)`) of days 7, 37 and 92: byte-identical to the samples.
- Distributions on days 6/20/37/42/81/92 look like natural heavy-tailed
  object sizes:
  - p50 914-1,189, p99 45-60 KB, max 2,891,887
  - top values are repeated static-object sizes (42/43, 914, 169, 8712, 4930)
  - adjacent-equal rate 2-5%
  - no duplicate 4 KB windows across the 46 samples
- NO_SIZE and 0 both mostly carry publisher status index 13 (no-body
  responses logged as `-` or `0` by different servers). This is native
  representation, not a remap.
- Rights: I read the grant in the downloaded `WorldCup.html` and confirmed
  the ITA archive-wide use terms with curl.
- Novelty:
  - `novelty.py --url` crashes on a malformed corpus URL (a tool bug), so I
    used term searches: worldcup98, WorldCup, wc_day, ita.ee.lbl, Internet
    Traffic Archive, access log, http response, response size, Arlitt, object
    size, cdn, web server, nginx.
  - The only hits were unrelated or adjacent families (Azure blob bytes,
    Wikimedia TTFB). There were no downstream hits.
  - `--type/--instrument/--archive` returned 0/0/0.
- Strict v2 (driver): STRONG. The redundant, sibling, fill and interleave
  lists are all empty.
- Cosmetic, not blocking: README line 3 still reads "staging draft ... Not
  yet downloaded or built" and one heading says "Expected scope". The figures
  in that section match the realized output exactly. Six accepted READMEs
  carry the same stale status line.
