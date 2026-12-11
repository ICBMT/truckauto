# Census CSV drop folder

Any `*.csv` here shows up as the **Census CSV** source on the Harvest page.

You usually do not need this: the **US DOT Open Data** source streams FMCSA's
Company Census File straight from `data.transportation.gov` with no key. Use this
folder when you already have an extract on disk, are working offline, or want to
import a filtered slice (one state, one fleet size band) without a full sweep.

Downloads live on the US DOT portal:

- Company Census File — <https://data.transportation.gov/d/az4n-8mr2>
  (export CSV from the dataset page, or pull pages through its SODA API)

Required columns: a DOT number or a company name, plus a phone number or email.
These are also recognised (case-insensitive, FMCSA naming plus common variants):

| Canonical | Common headers |
|---|---|
| `DOT_NUMBER` | dot, usdot, dot_number |
| `LEGAL_NAME` | company, company_name, carrier, legal_name |
| `DBA_NAME` | dba, dba_name |
| `TELEPHONE` | phone, phone_number, tel |
| `EMAIL` | email, email_address |
| `CELL_PHONE` | cell, cell_phone |
| `PHY_STATE` | state, physical_state, phy_state |
| `PHY_CITY` | city, phy_city |
| `ALLOWED_TO_OPERATE` | authorized, authority_status |
| `MCS150_DATE` | mcs_150_date, mcs150_date |
| `POWER_UNITS` | trucks, units, power_units |
| `TOTAL_DRIVERS` | drivers, total_drivers |
| `COMPANY_OFFICER_1` | officer, contact_name |

Large files are streamed row by row — a multi-hundred-megabyte extract is fine.
