from decimal import Decimal

from rest_framework.test import APITestCase

from .models import Account, Transfer


class HealthTests(APITestCase):
    def test_health_ok(self):
        r = self.client.get("/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["db"], "ok")


class AccountTests(APITestCase):
    def test_create_account(self):
        r = self.client.post("/accounts", {"owner": "veysel", "balance": "100.00"}, format="json")
        self.assertEqual(r.status_code, 201)
        self.assertEqual(Account.objects.get().balance, Decimal("100.00"))

    def test_negative_balance_rejected(self):
        r = self.client.post("/accounts", {"owner": "x", "balance": "-5"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(Account.objects.count(), 0)


class TransferTests(APITestCase):
    def setUp(self):
        self.a = Account.objects.create(owner="a", balance=Decimal("100.00"))
        self.b = Account.objects.create(owner="b", balance=Decimal("0.00"))

    def transfer(self, amount, to=None):
        to = to or self.b
        return self.client.post(
            "/transfers",
            {"from_account": self.a.id, "to_account": to.id, "amount": amount},
            format="json",
        )

    def test_transfer_moves_money(self):
        r = self.transfer("30.00")
        self.assertEqual(r.status_code, 201)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.a.balance, Decimal("70.00"))
        self.assertEqual(self.b.balance, Decimal("30.00"))

    def test_insufficient_balance_changes_nothing(self):
        r = self.transfer("1000.00")
        self.assertEqual(r.status_code, 400)
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual(self.a.balance, Decimal("100.00"))
        self.assertEqual(self.b.balance, Decimal("0.00"))
        self.assertEqual(Transfer.objects.count(), 0)

    def test_zero_or_negative_amount_rejected(self):
        self.assertEqual(self.transfer("0").status_code, 400)
        self.assertEqual(self.transfer("-10").status_code, 400)

    def test_same_account_rejected(self):
        self.assertEqual(self.transfer("10", to=self.a).status_code, 400)


class TransferRollbackTests(APITestCase):
    def test_failure_midway_rolls_back(self):
        from unittest.mock import patch

        a = Account.objects.create(owner="a", balance=Decimal("100.00"))
        b = Account.objects.create(owner="b", balance=Decimal("0.00"))

        with patch("wallet.views.Transfer.objects.create", side_effect=RuntimeError("DB koptu")):
            with self.assertRaises(RuntimeError):
                self.client.post(
                    "/transfers",
                    {"from_account": a.id, "to_account": b.id, "amount": "30.00"},
                    format="json",
                )

        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual(a.balance, Decimal("100.00"))
        self.assertEqual(b.balance, Decimal("0.00"))


class MetricsTests(APITestCase):
    def test_metrics_counts_transfers_and_routes(self):
        a = Account.objects.create(owner="a", balance=Decimal("10.00"))
        b = Account.objects.create(owner="b", balance=Decimal("0.00"))
        self.client.post("/transfers", {"from_account": a.id, "to_account": b.id, "amount": "1.00"}, format="json")
        r = self.client.get("/metrics", SERVER_PORT="9100")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b'minicuzdan_transfers_total{result="ok"}', r.content)
        # etiket URL kalıbı olmalı, tek tek id değil
        self.assertIn(b'route="transfers"', r.content)

    def test_metrics_hidden_on_app_port(self):
        # nginx/Ingress'in eriştiği uygulama portundan metrik sızmamalı
        r = self.client.get("/metrics", SERVER_PORT="8000")
        self.assertEqual(r.status_code, 404)
