from datetime import timedelta
from decimal import Decimal
from io import BytesIO

from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from apps.accounts.models import User
from apps.auditlog.models import AuditEvent
from apps.operations.models import CollectionProduct, FiscalParameter, PeriodPrice, PricePeriod, ProducerProduct, PurchaseTerms
from apps.operations.services.pricing import snapshot_terms, terms_at

from .factories import make_producer, make_user


class PriceCatalogTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.admin = make_user()
        cls.producer = make_producer()
        cls.milk = CollectionProduct.objects.get(code="leche")
        cls.whey = CollectionProduct.objects.get(code="suero")
        cls.milk_price = ProducerProduct.objects.create(producer=cls.producer, product=cls.milk, unit_price=1100)
        cls.whey_price = ProducerProduct.objects.create(producer=cls.producer, product=cls.whey, unit_price=850)
        cls.producer.deductions.add(FiscalParameter.objects.create(name="Retención de compra", rate=3))
        snapshot_terms(cls.producer)

    def setUp(self):
        self.client.force_login(self.admin)
        self.list_url = reverse("operations:current_prices")
        self.edit_url = reverse("operations:edit_price", args=[self.milk_price.pk])
        self.import_url = reverse("operations:import_prices")

    def workbook(self, **new_prices):
        response = self.client.get(self.list_url, {"export": "xlsx"})
        book = load_workbook(BytesIO(response.content))
        for row in book["Precios"].iter_rows(min_row=2):
            row[3].value = new_prices.get(row[1].value)
        return book

    def upload(self, book):
        buffer = BytesIO()
        book.save(buffer)
        return self.client.post(self.import_url, {
            "file": SimpleUploadedFile("precios.xlsx", buffer.getvalue()), "reason": "Ajuste de compra por litro",
        })

    def test_list_uses_current_period_precedence_and_terms(self):
        today = timezone.localdate()
        period = PricePeriod.objects.create(name="Vigente", start=today, end=today)
        PeriodPrice.objects.create(period=period, producer=self.producer, product=self.milk, start=today, end=today,
                                   price=1500, created_by=self.admin, reason="Tarifa temporal")
        PeriodPrice.objects.create(period=period, producer=self.producer, product=self.milk, start=today, end=today,
                                   price=1600, created_by=self.admin, exceptional=True, reason="Ajuste temporal")
        response = self.client.get(self.list_url, {"q": self.producer.document_number})
        self.assertContains(response, "$ 1.600,00")
        self.assertContains(response, "$ 1.100,00")
        self.assertContains(response, "Retención de compra")
        self.assertContains(self.client.get(self.edit_url), "tiene prioridad")
        self.assertEqual(terms_at(self.producer, self.milk, timezone.now())[0], Decimal(1600))

    def test_individual_change_preserves_prior_terms_and_shows_comparison(self):
        historical_time = timezone.now()
        response = self.client.post(self.edit_url, {"previous": 1100, "new_price": "1255.50", "reason": "Acuerdo individual"}, follow=True)
        self.assertContains(response, "$ 1.100,00")
        self.assertContains(response, "$ 1.255,50")
        self.assertContains(response, "Acuerdo individual")
        self.assertContains(self.client.get(reverse("operations:price_changes")), "Individual")
        self.milk_price.refresh_from_db()
        self.assertEqual(self.milk_price.unit_price, Decimal("1255.50"))
        self.assertEqual(terms_at(self.producer, self.milk, historical_time)[0], Decimal(1100))
        price, adjustments = terms_at(self.producer, self.milk, timezone.now())
        self.assertEqual(price, Decimal("1255.50"))
        self.assertEqual(adjustments[0]["name"], "Retención de compra")

    def test_excel_updates_only_selected_rows_and_retry_keeps_one_audit_event(self):
        workbook = self.workbook(leche="1,50")
        result = self.upload(workbook)
        self.assertEqual(result.status_code, 302)
        self.assertContains(self.client.get(result.url), "$ 1,50")
        self.milk_price.refresh_from_db()
        self.whey_price.refresh_from_db()
        self.assertEqual(self.milk_price.unit_price, Decimal("1.50"))
        self.assertEqual(self.whey_price.unit_price, Decimal(850))
        self.assertRedirects(self.upload(workbook), self.list_url)
        self.assertEqual(AuditEvent.objects.filter(changes__has_key="price_batch").count(), 1)
        self.assertEqual(PurchaseTerms.objects.filter(producer=self.producer, product=self.milk).count(), 2)

    def test_invalid_and_stale_workbooks_leave_all_rows_intact(self):
        invalid = self.upload(self.workbook(leche=1300, suero="-1"))
        self.assertContains(invalid, "Precio inválido")
        workbook = self.workbook(leche=1300, suero=950)
        self.client.post(self.edit_url, {"previous": 1100, "new_price": 1250, "reason": "Acuerdo individual"})
        stale = self.upload(workbook)
        self.assertContains(stale, "cambió")
        self.milk_price.refresh_from_db()
        self.whey_price.refresh_from_db()
        self.assertEqual(self.milk_price.unit_price, Decimal(1250))
        self.assertEqual(self.whey_price.unit_price, Decimal(850))

    def test_excel_groups_multiple_changes_in_one_batch(self):
        result = self.upload(self.workbook(leche=1250, suero=0))
        response = self.client.get(result.url)
        self.assertContains(response, "2 cambios en este lote")
        self.assertContains(response, "$ 1.250,00")
        self.assertContains(response, "$ 0,00")
        self.assertEqual(terms_at(self.producer, self.whey, timezone.now())[0], Decimal(0))

    def test_accounting_can_view_but_cannot_write(self):
        self.client.force_login(make_user(username="contabilidad", role=User.Role.ACCOUNTING))
        self.assertContains(self.client.get(self.list_url), "$ 1.100,00")
        self.assertEqual(self.client.get(self.edit_url).status_code, 403)
        self.assertEqual(self.client.post(self.import_url).status_code, 403)
