# Bank Payment Arabic — Release Candidate 2

Module version: 19.0.1.14.2

Developer: Yahya alnajjar

Email: y.alnajjar@outlook.sa

Created by: yahya alnajjar

## Changes from RC1

- Classify Bank Remittance Tracking as an application so it appears in the Apps list.
- Add a dedicated Transfer Management app menu with direct bank and ordinary request
  entries, tracking, control center, partial returns, and reporting.
- Keep existing Accounting / Vendors menus and access groups unchanged.
- Include Arabic menu translations and automated menu-link tests.
- Use a new version and immutable package tag; do not overwrite RC1.

## Package and acceptance

- Includes 14 Odoo 19 addons and the Arabic installation guide (INSTALL_AR.md).
- Install or upgrade account_remittance_tracking on staging; copying code alone does not
  install the application.
- This candidate requires new CI and Enterprise acceptance checks before production.
