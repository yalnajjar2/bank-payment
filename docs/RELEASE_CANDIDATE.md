# Bank Payment Arabic — Release Candidate 1

Module version: 19.0.1.14.1

Developer: Yahya alnajjar

Email: y.alnajjar@outlook.sa

Created by: yahya alnajjar

## Package

- Odoo 19 source distribution with all 14 addons, Arabic catalogs, and license notices.
- Installation target: Odoo.sh or self-hosted Odoo 19.
- Install the `account_remittance_tracking` addon and its dependencies.
- See [Arabic installation guide](INSTALL_AR.md).
- The package workflow generates a ZIP archive and SHA-256 checksum from a pinned
  commit.

## Validation

The preceding code commit passed Odoo and OCB CI, including reloading the installed
remittance module. This candidate does not change the addon code or module version. It
adds release packaging and formats installation documentation.

This is a pre-release for staging and user acceptance testing. Production approval
requires actual Enterprise installation, database-upgrade validation, and financial and
technical sign-off under [UAT release gates](UAT_RELEASE_GATE.md).
