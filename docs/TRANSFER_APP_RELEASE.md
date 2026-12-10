# Transfer Management — standalone distribution

Version: 19.0.1.14.2 (RC2)

Developer: Yahya alnajjar

Email: y.alnajjar@outlook.sa

Created by: yahya alnajjar

## Distribution

- Complete bundle: account_remittance_tracking, account_payment_order, and
  account_payment_mode.
- Addon-only archive: account_remittance_tracking, for environments that already
  have compatible OCA dependencies installed.
- Odoo standard dependencies: account, base_iban, and mail.

Original OCA authorship and licenses remain intact. The dedicated app is called
Transfer Management (إدارة الحوالات). No other bank-payment addons are required
by its manifest dependency chain.

## Installation

Extract the archive into the Odoo.sh repository or configured addons path. Avoid
duplicate addon folders if OCA dependencies are already available. Update the Apps
list, install or upgrade Bank Remittance Tracking, and open Transfer Management.

Grant the payment-management role to operators and Remittance Approver to
independent approvers. Existing Accounting / Vendors menus remain available.

This distribution is for Odoo.sh or self-hosted Odoo 19, not Odoo Online's Import
Module feature. It is a release candidate; perform Enterprise acceptance and
database upgrade tests on staging before production. See INSTALL_AR.md and
UAT_RELEASE_GATE.md.
