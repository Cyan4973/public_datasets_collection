#!/usr/bin/env python3
"""Extract the ASP.NET postback state from a fetched TranStats DL_SelectFields
form page and print a curl config fragment (one `data-urlencode` line per
field) that requests one data year of the T-100 Segment (All Carriers) table.

Usage: form_fields.py FORM_HTML YEAR FIELD [FIELD ...]  > post.curlrc

Fails (exit 2) if the page is not the expected form: missing hidden state,
missing checkbox for a requested field, or YEAR not offered in cboYear.
No network access; curl does the I/O in download.sh.
"""
import html
import re
import sys


def die(msg):
    print("form_fields: " + msg, file=sys.stderr)
    sys.exit(2)


def main():
    if len(sys.argv) < 4:
        die("usage: form_fields.py FORM_HTML YEAR FIELD [FIELD ...]")
    path, year, fields = sys.argv[1], sys.argv[2], sys.argv[3:]
    with open(path, "rb") as fh:
        page = fh.read().decode("utf-8", "replace")
    m = re.search(r'<form method="post" action="([^"]*)" id="form1">(.*?)</form>', page, re.S)
    if not m:
        die("form1 not found")
    action = html.unescape(m.group(1))
    if "DL_SelectFields.aspx" not in action or "gnoyr_VQ=FMG" not in action:
        die("unexpected form action %r" % action)
    form = m.group(2)
    state = {}
    for name in ("__VIEWSTATE", "__VIEWSTATEGENERATOR", "__EVENTVALIDATION"):
        sm = re.search(r'<input type="hidden" name="%s" id="%s" value="([^"]*)"' % (name, name), form)
        if not sm or not sm.group(1):
            die("hidden field %s missing" % name)
        state[name] = html.unescape(sm.group(1))
    boxes = set(re.findall(r'<input id="([A-Za-z_]+)" type="checkbox" name="\1"', form))
    for f in fields + ["chkDownloadZip"]:
        if f not in boxes:
            die("checkbox %s missing from form" % f)
    ym = re.search(r'<select name="cboYear".*?</select>', form, re.S)
    if not ym or year not in re.findall(r'<option[^>]*value="(\d{4})"', ym.group(0)):
        die("year %s not offered by cboYear" % year)
    for sel in ("cboGeography", "cboPeriod"):
        sm = re.search(r'<select name="%s".*?</select>' % sel, form, re.S)
        if not sm or '"All"' not in sm.group(0):
            die("select %s lacks option All" % sel)
    pairs = list(state.items())
    pairs += [("cboGeography", "All"), ("cboYear", year), ("cboPeriod", "All")]
    pairs += [(f, "on") for f in fields]
    pairs += [("chkDownloadZip", "on"), ("btnDownload", "Download")]
    for k, v in pairs:
        if '"' in v or "\\" in v or "\n" in v:
            die("unexpected character in value of %s" % k)
        print('data-urlencode = "%s=%s"' % (k, v))


if __name__ == "__main__":
    main()
