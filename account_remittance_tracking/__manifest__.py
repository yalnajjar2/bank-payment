# This fork-specific addon is not an official OCA contribution.
# pylint: disable=manifest-required-author
{
    "name": "Bank Remittance Tracking",
    "summary": "Track outbound remittances independently of accounting status",
    "version": "19.0.1.10.0",
    "category": "Accounting/Accounting",
    "license": "AGPL-3",
    "author": "Community contributors",
    "website": "https://github.com/yalnajjar2/bank-payment",
    "development_status": "Beta",
    "depends": ["account_payment_order", "mail"],
    "data": [
        "security/remittance_security.xml",
        "security/ir.model.access.csv",
        "data/sequence.xml",
        "data/transfer_request_sequence.xml",
        "data/remittance_followup.xml",
        "wizard/remittance_transition_views.xml",
        "wizard/financial_review_views.xml",
        "views/remittance_tracking_views.xml",
        "views/transfer_request_views.xml",
        "views/payment_order_remittance.xml",
        "views/partial_return_views.xml",
        "report/transfer_reports.xml",
    ],
    "installable": True,
    "application": False,
}
