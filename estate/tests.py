from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from estate import services
from estate.forms import ApplicationForm, ListingForm, PropertyForm
from estate.models import (Application, Contract, District, Listing, Payment, Property, PropertyType)
from estate.selectors import filter_listings
from reports.services import debtors, district_stats, income_totals, occupancy


class RentTestCase(TestCase):
    """Объект с опубликованным объявлением (30 000 руб./мес., залог 30 000, минимум 3 мес.)."""

    @classmethod
    def setUpTestData(cls):
        cls.manager = User.objects.create_user('m', password='x', role=User.Role.MANAGER)
        cls.owner = User.objects.create_user('o', password='x', role=User.Role.OWNER, last_name='Белов')
        cls.other_owner = User.objects.create_user('o2', password='x', role=User.Role.OWNER)
        cls.tenant = User.objects.create_user('t', password='x', role=User.Role.TENANT, last_name='Петров')
        cls.tenant2 = User.objects.create_user('t2', password='x', role=User.Role.TENANT)
        cls.district = District.objects.create(name='Советский')
        cls.type = PropertyType.objects.create(name='Квартира')
        cls.prop = Property.objects.create(owner=cls.owner, type=cls.type, district=cls.district,
                                           address='ул. Мира, 1, кв. 1', area=Decimal('50.0'), rooms=2, floor=3,
                                           floors_total=9, description='Уютная квартира с ремонтом ' * 3)
        cls.today = timezone.localdate()
        cls.listing = Listing.objects.create(
            property=cls.prop, title='2-комнатная', price=Decimal('30000'), deposit=Decimal('30000'),
            min_term_months=3, available_from=cls.today, status=Listing.Status.PUBLISHED,
            published_at=timezone.now())

    def apply(self, tenant=None, days=5, term=6):
        return services.apply_for_listing(tenant or self.tenant, self.listing, self.today + timedelta(days=days), term)

    def signed_contract(self, days=2, term=6):
        app = self.apply(days=days, term=term)
        contract = services.approve_application(app, self.owner)
        services.sign_contract(contract, self.tenant)
        contract.refresh_from_db()
        return contract


class PublicationTests(RentTestCase):
    def draft(self, **kwargs):
        prop = Property.objects.create(owner=self.owner, type=self.type, district=self.district, address='ул. Новая, 5',
                                       area=Decimal('40'), rooms=1, floor=1, floors_total=5, description='Описание ' * 10)
        return Listing.objects.create(property=prop, title='Новое', price=Decimal('20000'), available_from=self.today,
                                      **kwargs)

    def test_submit_requires_photo(self):
        listing = self.draft()
        with self.assertRaisesMessage(ValidationError, 'фотографию'):
            services.submit_listing(listing, self.owner)

    def test_moderation_flow(self):
        listing = self.draft()
        listing.property.photo = 'properties/x.png'
        listing.property.save()
        services.submit_listing(listing, self.owner)
        with self.assertRaises(PermissionDenied):
            services.approve_listing(listing, self.owner)
        services.reject_listing(listing, self.manager, 'Укажите условия оплаты коммунальных услуг')
        self.assertEqual(listing.status, Listing.Status.DRAFT)
        services.submit_listing(listing, self.owner)
        services.approve_listing(listing, self.manager)
        self.assertEqual(listing.status, Listing.Status.PUBLISHED)

    def test_one_open_listing_per_property(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Listing.objects.create(property=self.prop, title='Дубль', price=1, available_from=self.today,
                                   status=Listing.Status.PUBLISHED)
        form = ListingForm(data={'title': 'Ещё', 'price': 100, 'deposit': 0, 'min_term_months': 3,
                                 'available_from': self.today}, prop=self.prop)
        self.assertFalse(form.is_valid())


class ApplicationTests(RentTestCase):
    def test_owner_cannot_apply_and_rules(self):
        with self.assertRaises(ValidationError):
            services.apply_for_listing(self.owner, self.listing, self.today, 6)
        with self.assertRaisesMessage(ValidationError, 'Минимальный срок'):
            self.apply(term=2)
        with self.assertRaisesMessage(ValidationError, 'в прошлом'):
            services.apply_for_listing(self.tenant, self.listing, self.today - timedelta(days=1), 6)

    def test_duplicate_and_limit(self):
        self.apply()
        with self.assertRaisesMessage(ValidationError, 'уже подали'):
            self.apply()

    def test_max_open_applications(self):
        for i in range(3):
            p = Property.objects.create(owner=self.owner, type=self.type, district=self.district,
                                        address=f'ул. Лимит, {i}', area=Decimal('30'), rooms=1)
            l = Listing.objects.create(property=p, title=f'L{i}', price=1000, available_from=self.today,
                                       status=Listing.Status.PUBLISHED)
            services.apply_for_listing(self.tenant, l, self.today, 6)
        with self.assertRaisesMessage(ValidationError, 'заявок на рассмотрении'):
            self.apply()

    def test_withdraw_and_reject(self):
        app = self.apply()
        with self.assertRaises(PermissionDenied):
            services.withdraw_application(app, self.tenant2)
        services.withdraw_application(app, self.tenant)
        self.assertEqual(app.status, Application.Status.WITHDRAWN)
        app2 = self.apply(self.tenant2)
        with self.assertRaises(PermissionDenied):
            services.reject_application(app2, self.other_owner, 'нет')
        services.reject_application(app2, self.owner, 'Объект сдан')
        self.assertEqual(app2.status, Application.Status.REJECTED)

    def test_form_checks_available_from(self):
        listing = Listing.objects.get(pk=self.listing.pk)
        Listing.objects.filter(pk=listing.pk).update(available_from=self.today + timedelta(days=20))
        listing.refresh_from_db()
        form = ApplicationForm(data={'desired_start': self.today + timedelta(days=2), 'term_months': 6,
                                     'residents': 1}, listing=listing)
        self.assertIn('desired_start', form.errors)


class ContractTests(RentTestCase):
    def test_approve_creates_contract_and_sign_builds_schedule(self):
        app = self.apply(days=3, term=6)
        contract = services.approve_application(app, self.owner)
        self.assertEqual(contract.status, Contract.Status.PENDING)
        self.assertEqual(contract.end_date, services.add_months(contract.start_date, 6) - timedelta(days=1))
        with self.assertRaises(PermissionDenied):
            services.sign_contract(contract, self.owner)
        services.sign_contract(contract, self.tenant)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.ACTIVE)
        self.assertEqual(contract.payments.filter(kind='rent').count(), 6)
        self.assertEqual(contract.payments.filter(kind='deposit').count(), 1)
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, Listing.Status.RENTED)

    def test_second_contract_forbidden_and_other_applications_rejected(self):
        app1, app2 = self.apply(), self.apply(self.tenant2)
        contract = services.approve_application(app1, self.owner)
        with self.assertRaisesMessage(ValidationError, 'уже есть договор'):
            services.approve_application(app2, self.owner)
        services.sign_contract(contract, self.tenant)
        app2.refresh_from_db()
        self.assertEqual(app2.status, Application.Status.REJECTED)

    def test_only_owner_approves(self):
        app = self.apply()
        with self.assertRaises(PermissionDenied):
            services.approve_application(app, self.other_owner)

    def test_terminate_cancels_future_payments_and_frees_listing(self):
        contract = self.signed_contract()
        with self.assertRaisesMessage(ValidationError, 'причину'):
            services.terminate_contract(contract, self.tenant, 'мало')
        services.terminate_contract(contract, self.tenant, 'Переезд в другой город')
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.TERMINATED)
        self.assertFalse(contract.payments.filter(status=Payment.Status.PENDING, due_date__gt=self.today).exists())
        self.listing.refresh_from_db()
        self.assertEqual(self.listing.status, Listing.Status.PUBLISHED)

    def test_cancel_before_signing(self):
        contract = services.approve_application(self.apply(), self.owner)
        services.cancel_contract(contract, self.tenant)
        self.assertEqual(contract.status, Contract.Status.CANCELLED)

    def test_contract_expires(self):
        contract = self.signed_contract()
        Contract.objects.filter(pk=contract.pk).update(start_date=self.today - timedelta(days=400),
                                                       end_date=self.today - timedelta(days=1))
        self.assertEqual(services.refresh_contracts(), 1)
        contract.refresh_from_db()
        self.assertEqual(contract.status, Contract.Status.COMPLETED)

    def test_db_allows_one_open_contract(self):
        contract = self.signed_contract()
        app2 = Application.objects.create(listing=self.listing, tenant=self.tenant2, desired_start=self.today,
                                          term_months=6)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Contract.objects.create(application=app2, listing=self.listing, tenant=self.tenant2, owner=self.owner,
                                    start_date=self.today, end_date=self.today + timedelta(days=100),
                                    term_months=3, monthly_price=1)

    def test_add_months_end_of_month(self):
        from datetime import date
        self.assertEqual(services.add_months(date(2026, 1, 31), 1), date(2026, 2, 28))
        self.assertEqual(services.add_months(date(2026, 11, 15), 3), date(2027, 2, 15))


class PaymentTests(RentTestCase):
    def test_confirm_payment_and_penalty(self):
        contract = self.signed_contract(days=1)
        rent = contract.payments.filter(kind='rent').order_by('due_date').first()
        Payment.objects.filter(pk=rent.pk).update(due_date=self.today - timedelta(days=10))
        rent.refresh_from_db()
        self.assertEqual(services.current_penalty(rent), Decimal('300.00'))   # 30 000 × 0,1 % × 10 дней
        with self.assertRaises(PermissionDenied):
            services.confirm_payment(rent, self.tenant)
        services.confirm_payment(rent, self.owner)
        rent.refresh_from_db()
        self.assertEqual((rent.status, rent.penalty), (Payment.Status.PAID, Decimal('300.00')))
        with self.assertRaises(ValidationError):
            services.confirm_payment(rent, self.owner)

    def test_overdue_refresh(self):
        contract = self.signed_contract(days=1)
        Payment.objects.filter(contract=contract, kind='rent').order_by('due_date')[:1]
        first = contract.payments.filter(kind='rent').order_by('due_date').first()
        Payment.objects.filter(pk=first.pk).update(due_date=self.today - timedelta(days=3))
        self.assertEqual(services.refresh_payments(), 1)
        first.refresh_from_db()
        self.assertEqual(first.status, Payment.Status.OVERDUE)

    def test_review_requires_payment(self):
        contract = self.signed_contract(days=0)
        self.assertFalse(services.can_review(self.tenant, self.prop))
        rent = contract.payments.filter(kind='rent').order_by('due_date').first()
        services.confirm_payment(rent, self.owner)
        self.assertTrue(services.can_review(self.tenant, self.prop))
        services.leave_review(self.tenant, self.prop, 5, 'Отличная квартира, рекомендую')
        with self.assertRaisesMessage(ValidationError, 'уже оставили'):
            services.leave_review(self.tenant, self.prop, 4, 'Повторный отзыв об объекте')


class QueryTests(RentTestCase):
    def test_search_and_filters(self):
        data = {'q': 'мира', 'district': self.district, 'rooms': '2', 'price_max': Decimal('35000')}
        self.assertEqual(list(filter_listings(data, self.owner)), [self.listing])
        self.assertEqual(list(filter_listings({'price_max': Decimal('1000')}, self.owner)), [])
        self.assertEqual(list(filter_listings({'rooms': '4'}, self.owner)), [])

    def test_price_per_m2_and_sort(self):
        row = filter_listings({'sort': 'price_m2'}, self.owner).get()
        self.assertEqual(row.price_m2, Decimal('600'))

    def test_reports(self):
        contract = self.signed_contract(days=0)
        rent = contract.payments.filter(kind='rent').order_by('due_date').first()
        services.confirm_payment(rent, self.owner)
        totals = income_totals(self.today - timedelta(days=1), self.today)
        self.assertEqual(totals['rent'], Decimal('30000'))
        d = district_stats().get(pk=self.district.pk)
        self.assertEqual((d.objects, d.rented, d.free), (1, 1, 0))
        self.assertEqual(occupancy()['percent'], 100.0)
        Payment.objects.filter(pk=contract.payments.filter(kind='rent').order_by('-due_date').first().pk).update(
            status='overdue', due_date=self.today - timedelta(days=5))
        self.assertEqual(debtors().get(pk=self.tenant.pk).debt, Decimal('30000'))


class FormTests(RentTestCase):
    def test_property_form_checks(self):
        form = PropertyForm(data={'type': self.type.pk, 'district': self.district.pk, 'address': 'УЛ. МИРА, 1, КВ. 1',
                                  'area': 50, 'rooms': 2, 'floor': 3, 'floors_total': 9})
        self.assertIn('address', form.errors)
        form = PropertyForm(data={'type': self.type.pk, 'district': self.district.pk, 'address': 'Новая, 2',
                                  'area': 20, 'rooms': 5, 'floor': 12, 'floors_total': 9})
        self.assertIn('area', form.errors)
        self.assertIn('floor', form.errors)


class AccessTests(RentTestCase):
    def test_public_pages(self):
        for url in ('/', '/listings/', self.listing.get_absolute_url(), '/accounts/register/'):
            self.assertEqual(self.client.get(url).status_code, 200, url)

    def test_draft_hidden(self):
        Listing.objects.filter(pk=self.listing.pk).update(status='draft')
        self.client.force_login(self.tenant)
        self.assertEqual(self.client.get(self.listing.get_absolute_url()).status_code, 403)

    def test_tenant_has_no_owner_or_manager_pages(self):
        self.client.force_login(self.tenant)
        for name in ('estate:property_add', 'estate:property_list', 'estate:user_list', 'reports:dashboard',
                     'estate:log_list', 'estate:dict_list', 'estate:listing_manage'):
            self.assertEqual(self.client.get(reverse(name)).status_code, 403, name)

    def test_foreign_contract_hidden(self):
        contract = self.signed_contract()
        self.client.force_login(self.tenant2)
        self.assertEqual(self.client.get(contract.get_absolute_url()).status_code, 403)
        self.client.force_login(self.other_owner)
        self.assertEqual(self.client.get(contract.get_absolute_url()).status_code, 403)
        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(contract.get_absolute_url()).status_code, 200)

    def test_other_owner_cannot_edit_property(self):
        self.client.force_login(self.other_owner)
        self.assertEqual(self.client.get(reverse('estate:property_edit', args=[self.prop.pk])).status_code, 403)

    def test_apply_via_form(self):
        self.client.force_login(self.tenant)
        r = self.client.post(reverse('estate:application_apply', args=[self.listing.pk]), {
            'desired_start': (self.today + timedelta(days=3)).isoformat(), 'term_months': 6, 'residents': 2,
            'message': 'Здравствуйте'})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(Application.objects.filter(tenant=self.tenant, listing=self.listing).exists())

    def test_register_roles(self):
        r = self.client.post(reverse('accounts:register'), {
            'username': 'newowner', 'role': 'owner', 'last_name': 'Новиков', 'first_name': 'Иван', 'email': 'n@x.ru',
            'phone': '+79990001122', 'password1': 'Strong-pass-123', 'password2': 'Strong-pass-123'})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(User.objects.get(username='newowner').role, User.Role.OWNER)
        self.client.logout()
        r = self.client.post(reverse('accounts:register'), {
            'username': 'hacker', 'role': 'manager', 'last_name': 'А', 'first_name': 'Б', 'email': 'h@x.ru',
            'phone': '+79990001133', 'password1': 'Strong-pass-123', 'password2': 'Strong-pass-123'})
        self.assertEqual(r.status_code, 200)    # роль «менеджер» при регистрации недоступна
        self.assertFalse(User.objects.filter(username='hacker').exists())

    def test_cyrillic_search_ignores_case(self):
        self.assertEqual(list(filter_listings({'q': 'МИРА'}, self.owner)), [self.listing])
