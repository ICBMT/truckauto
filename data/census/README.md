# Census CSV drop folder

Any `*.csv` here shows up as the **Census CSV file** source on the Harvest page.

**SAMPLE-census.csv** is fabricated demo data (10 rows) so you can exercise the
pipeline without an FMCSA key. Delete it before using real data.

For real data, download a motor-carrier census extract from the FMCSA
(SAFER / SMS download pages) and drop it here. Required columns: a DOT number or a
company name, plus a phone number. These are also recognised:

| Canonical | Common headers |
|---|---|
| `DOT_NUMBER` | dot, usdot |
| `LEGAL_NAME` | company, company_name, carrier |
| `TELEPHONE` | phone, phone_number, tel |
| `PHY_STATE` | state, physical_state |
| `ALLOWED_TO_OPERATE` | authorized, authority_status |
| `MCS150_DATE` | mcs_150_date |
| `POWER_UNITS` | trucks, units |
| `TOTAL_DRIVERS` | drivers |

Large files are streamed row by row — a multi-hundred-megabyte extract is fine.
