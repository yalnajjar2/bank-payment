# This fork-specific addon is not an official OCA contribution.
# pylint: disable=manifest-required-author
{
    "name": "Bank Remittance Tracking",
    "summary": "Track outbound remittances independently of accounting status",
    "version": "19.0.1.14.0",
    "category": "Accounting/Accounting",
    "license": "AGPL-3",
    "author": "Yahya alnajjar, Community contributors",
    "maintainer": "Yahya alnajjar",
    "description": """Arabic bank payment and remittance tracking extension.
Developer: Yahya alnajjar
Email: y.alnajjar@outlook.sa
Created by: yahya alnajjar
Original OCA authorship and licenses are preserved.
""",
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
        "wizard/refund_review_views.xml",
        "views/remittance_tracking_views.xml",
        "views/transfer_request_views.xml",
        "views/payment_order_remittance.xml",
        "views/partial_return_views.xml",
        "wizard/control_center_views.xml",
        "report/transfer_reports.xml",
        "wizard/register_report_views.xml",
        "report/register_report.xml",
    ],
    "installable": True,
    "application": False,
}
