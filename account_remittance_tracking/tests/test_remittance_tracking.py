# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).
from odoo.exceptions import UserError, ValidationError
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install")
class TestRemittanceTracking(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.partner = cls.env["res.partner"].create({"name": "Remittance test supplier"})
        cls.journal = cls.env["account.journal"].create({
            "name": "Remittance Test Bank", "code": "RMTST", "type": "bank",
            "company_id": cls.env.company.id,
        })
        cls.model = cls.env["account.remittance.tracking"]

    def _create(self, **kwargs):
        return self.model.create({
            "partner_id": self.partner.id, "amount": 100,
            "journal_id": self.journal.id, **kwargs,
        })

    def _change(self, rec, state):
        rec.write({"state": state, "transition_note": "Recorded external evidence"})

    def test_normal_lifecycle(self):
        rec = self._create()
        for state in ("bank_draft", "submitted", "processing", "awaiting_supplier", "confirmed"):
            self._change(rec, state)
        self.assertEqual(rec.state, "confirmed")
        self.assertTrue(rec.last_transition_at)
        self.assertTrue(rec.last_transition_by)
        self.assertEqual(rec.transition_note, "Recorded external evidence")
        with self.assertRaises(UserError):
            rec.unlink()

    def test_hold_and_return(self):
        rec = self._create()
        for state in ("bank_draft", "submitted", "on_hold", "processing", "awaiting_supplier", "confirmed", "returned"):
            self._change(rec, state)
        self.assertEqual(rec.state, "returned")
        with self.assertRaises(UserError):
            self._change(rec, "draft")

    def test_invalid_changes(self):
        rec = self._create()
        with self.assertRaises(UserError):
            self._change(rec, "confirmed")
        with self.assertRaises(UserError):
            rec.write({"state": "bank_draft"})
        with self.assertRaises(UserError):
            rec.write({"last_transition_by": False})
        with self.assertRaises(UserError):
            self._create(state="confirmed")
        with self.assertRaises(ValidationError), self.env.cr.savepoint():
            self._create(amount=-1)
        self._change(rec, "bank_draft")
        with self.assertRaises(UserError):
            rec.write({"amount": 200})
