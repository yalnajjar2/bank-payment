Bank Remittance Tracking
========================

Odoo 19 addon for manually recording outbound bank transfer stages, optionally
linked to an existing OCA payment. It does not initiate bank transfers, alter
accounting payment states or confirm receipt automatically.

Install account_remittance_tracking, enable Arabic in Settings, and navigate
to Accounting / Vendors / Bank Remittance Tracking. Assign the OCA Payments
group to operators and the accounting read-only group to auditors.

Changes require a note and are tracked in the chatter. Validate the real bank
or supplier evidence before changing state. This is a release candidate.

Arabic release 19.0.1.1.0
-------------------------

Includes Kanban and list views, follow-up dates and responsible officers,
explicit bank execution, evidence references, and read-only transition history.
See docs/AR_RELEASE_1_1.md at repository root for the Arabic deployment notes.
