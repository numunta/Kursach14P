"""Заполнение базы демонстрационными данными.

python manage.py seed_demo          — заполнить пустую базу
python manage.py seed_demo --flush  — удалить данные и заполнить заново
"""
import io
import random
from datetime import timedelta
from decimal import Decimal

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from accounts.models import User
from estate import services
from estate.history import log_operation, notify
from estate.models import (Amenity, Application, Contract, District, Favorite, Listing, Notification,
                           OperationLog, Payment, Property, PropertyReview, PropertyType)

PASSWORD = 'rent12345'

DISTRICTS = ['Бежицкий', 'Володарский', 'Советский', 'Фокинский']
TYPES = ['Квартира', 'Дом', 'Комната', 'Офис']
AMENITIES = ['Мебель', 'Холодильник', 'Стиральная машина', 'Интернет', 'Кондиционер', 'Парковка', 'Балкон', 'Лифт']

OWNERS = [('belov', 'Белов', 'Сергей', 'Петрович'), ('kuzmina', 'Кузьмина', 'Ирина', 'Андреевна'),
          ('orlov', 'Орлов', 'Виктор', 'Николаевич'), ('zaitseva', 'Зайцева', 'Марина', 'Олеговна')]
TENANTS = [('petrov', 'Петров', 'Дмитрий', 'Алексеевич'), ('smirnova', 'Смирнова', 'Елена', 'Игоревна'),
           ('volkov', 'Волков', 'Артём', 'Сергеевич'), ('sokolova', 'Соколова', 'Анна', 'Павловна'),
           ('lebedev', 'Лебедев', 'Кирилл', 'Денисович'), ('morozova', 'Морозова', 'Ольга', 'Викторовна'),
           ('nikitin', 'Никитин', 'Роман', 'Андреевич'), ('fedorova', 'Фёдорова', 'Мария', 'Сергеевна'),
           ('egorov', 'Егоров', 'Павел', 'Игоревич'), ('pavlova', 'Павлова', 'Дарья', 'Олеговна')]

# (адрес, тип, район, площадь, комнат, этаж, этажей, цена, удобства)
PROPERTIES = [
    ('ул. Красноармейская, 12, кв. 34', 'Квартира', 'Советский', '45.0', 1, 3, 9, 22000, [0, 1, 2, 3, 7]),
    ('пр-т Ленина, 58, кв. 11', 'Квартира', 'Володарский', '62.5', 2, 5, 9, 29000, [0, 1, 2, 3, 6, 7]),
    ('ул. Дуки, 33, кв. 7', 'Квартира', 'Бежицкий', '38.0', 1, 2, 5, 17000, [0, 1, 3]),
    ('ул. Ромашина, 6, кв. 52', 'Квартира', 'Фокинский', '75.0', 3, 7, 10, 34000, [0, 1, 2, 3, 4, 6, 7]),
    ('бул. Гагарина, 28, кв. 90', 'Квартира', 'Советский', '54.0', 2, 4, 9, 26000, [0, 1, 2, 3]),
    ('ул. Литейная, 15, кв. 3', 'Квартира', 'Бежицкий', '33.0', 1, 1, 5, 15000, [1, 3]),
    ('ул. Объездная, 41', 'Дом', 'Фокинский', '120.0', 4, 1, 2, 55000, [0, 1, 2, 3, 5, 6]),
    ('ул. Профсоюзов, 9', 'Дом', 'Володарский', '95.0', 3, 1, 2, 48000, [0, 1, 2, 5]),
    ('пер. Садовый, 4', 'Дом', 'Бежицкий', '80.0', 3, 1, 1, 38000, [0, 1, 2, 5]),
    ('ул. Красноармейская, 47, ком. 2', 'Комната', 'Советский', '16.0', 1, 2, 5, 9000, [0, 3]),
    ('ул. Трудовая, 20, ком. 5', 'Комната', 'Володарский', '14.5', 1, 3, 5, 8000, [3]),
    ('пр-т Московский, 99, оф. 12', 'Офис', 'Советский', '48.0', 2, 2, 5, 40000, [3, 4, 5, 7]),
    ('ул. Калинина, 61, оф. 3', 'Офис', 'Володарский', '30.0', 1, 1, 3, 28000, [3, 4]),
    ('ул. Фокина, 8, кв. 17', 'Квартира', 'Фокинский', '41.0', 1, 6, 9, 20000, [0, 1, 2, 3, 7]),
    ('ул. Никитина, 2, кв. 64', 'Квартира', 'Бежицкий', '58.0', 2, 8, 10, 27000, [0, 1, 2, 3, 6, 7]),
    ('ул. Крахмалева, 31, кв. 25', 'Квартира', 'Фокинский', '68.0', 3, 3, 5, 30000, [0, 1, 2]),
    ('ул. Степная, 14', 'Дом', 'Советский', '140.0', 5, 1, 2, 62000, [0, 1, 2, 3, 4, 5]),
    ('ул. Горького, 70, кв. 8', 'Квартира', 'Володарский', '36.0', 1, 2, 4, 16500, [1, 3]),
]

# для каждого объекта: статус объявления и сценарий
# active — действующий договор; done — завершённый договор; ended — расторгнутый; pending — договор ждёт подписи;
# apps — только заявки; none — без заявок
SCENARIO = ['active', 'active', 'active', 'active', 'active', 'done', 'active', 'done', 'ended', 'apps', 'apps',
            'apps', 'pending', 'apps', 'review', 'review', 'draft', 'archived']

REVIEWS = {5: 'Хорошая квартира, всё как в описании, владелец отвечает быстро.',
           4: 'Жильём доволен, есть небольшие замечания по шумоизоляции.',
           3: 'Нормально за свои деньги, но состояние требует ремонта.'}


def picture(label, color):
    img = Image.new('RGB', (640, 420), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, 619, 399], outline=(255, 255, 255), width=3)
    draw.text((40, 40), label, fill=(255, 255, 255))
    buf = io.BytesIO()
    img.save(buf, 'PNG')
    return ContentFile(buf.getvalue())


class Command(BaseCommand):
    help = 'Заполняет систему аренды демонстрационными данными'

    def add_arguments(self, parser):
        parser.add_argument('--flush', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        if options['flush']:
            for model in (OperationLog, Notification, PropertyReview, Favorite, Payment, Contract, Application,
                          Listing, Property, Amenity, PropertyType, District):
                model.objects.all().delete()
            User.objects.exclude(is_superuser=True).delete()
            User.objects.filter(username='admin').delete()
        elif Property.objects.exists():
            self.stdout.write(self.style.WARNING('Данные уже есть. Используйте --flush.'))
            return
        random.seed(14)
        self.today = timezone.localdate()
        self.now = timezone.now()

        User.objects.create_superuser('admin', 'admin@rent.local', PASSWORD, role=User.Role.MANAGER,
                                      last_name='Администратор', first_name='Системный')
        self.manager = User.objects.create_user('manager', 'manager@rent.local', PASSWORD, role=User.Role.MANAGER,
                                                last_name='Громова', first_name='Наталья', patronymic='Игоревна',
                                                phone='+74832000001')
        self.owners = [User.objects.create_user(l, f'{l}@mail.local', PASSWORD, role=User.Role.OWNER, last_name=ln,
                                                first_name=fn, patronymic=pt, phone=f'+7910100000{i}')
                       for i, (l, ln, fn, pt) in enumerate(OWNERS)]
        self.tenants = [User.objects.create_user(l, f'{l}@mail.local', PASSWORD, role=User.Role.TENANT,
                                                 last_name=ln, first_name=fn, patronymic=pt,
                                                 phone=f'+7920200000{i}') for i, (l, ln, fn, pt) in enumerate(TENANTS)]
        districts = {n: District.objects.create(name=n) for n in DISTRICTS}
        types = {n: PropertyType.objects.create(name=n) for n in TYPES}
        amenities = [Amenity.objects.create(name=n) for n in AMENITIES]

        colors = {'Квартира': (70, 110, 150), 'Дом': (90, 130, 90), 'Комната': (140, 110, 80), 'Офис': (110, 100, 140)}
        free_tenants = list(self.tenants)
        random.shuffle(free_tenants)
        tenant_iter = iter(free_tenants * 3)
        self.used_pairs = set()

        for i, row in enumerate(PROPERTIES):
            address, tname, dname, area, rooms, floor, floors, price, am = row
            owner = self.owners[i % len(self.owners)]
            prop = Property.objects.create(
                owner=owner, type=types[tname], district=districts[dname], address=address, area=Decimal(area),
                rooms=rooms, floor=floor, floors_total=floors,
                description=f'{tname} {area} м² в районе «{dname}». Чистое состояние, тихий двор, рядом остановка '
                            f'транспорта и магазины. Подходит для длительной аренды.')
            prop.photo.save(f'p{i}.png', picture(address, colors[tname]), save=True)
            prop.amenities.set([amenities[k] for k in am])
            self.build_listing(prop, SCENARIO[i], price, tenant_iter)

        self.create_reviews()
        self.create_favorites()
        self.stdout.write(self.style.SUCCESS(
            f'Готово. Пароль всех пользователей: {PASSWORD}. Логины: admin, manager, '
            + ', '.join(o[0] for o in OWNERS) + ', ' + ', '.join(t[0] for t in TENANTS)))

    # -----------------------------------------------------------------
    def make_listing(self, prop, price, status, available_from=None, days_ago=40):
        listing = Listing.objects.create(
            property=prop, title=f'{prop.type} {prop.area} м², {prop.district.name} район', price=Decimal(price),
            deposit=Decimal(price) if random.random() < 0.7 else Decimal(0), min_term_months=random.choice([3, 6, 6, 11]),
            available_from=available_from or self.today + timedelta(days=random.randint(0, 20)),
            utilities_included=random.random() < 0.3, pets_allowed=random.random() < 0.3,
            details='Предоплата за первый месяц, ежемесячная оплата до даты заселения.', status=status,
            published_at=self.now - timedelta(days=days_ago) if status in ('published', 'rented') else None)
        log_operation(listing, prop.owner, OperationLog.Action.CREATE, new_status='Черновик')
        return listing

    def next_tenant(self, tenant_iter, exclude=()):
        while True:
            t = next(tenant_iter)
            if t not in exclude:
                return t

    def make_application(self, listing, tenant, start, term, status, created_days_ago=20):
        app = Application.objects.create(listing=listing, tenant=tenant, desired_start=start, term_months=term,
                                         residents=random.randint(1, 3), status=status,
                                         message='Здравствуйте! Интересует ваш объект, готов(а) подписать договор.')
        Application.objects.filter(pk=app.pk).update(created_at=self.now - timedelta(days=created_days_ago),
                                                     decided_at=None if status == 'new' else self.now - timedelta(days=created_days_ago - 1))
        app.refresh_from_db()
        log_operation(app, tenant, OperationLog.Action.CREATE, new_status='На рассмотрении')
        return app

    def make_contract(self, listing, tenant, start_ago_days, term, status):
        start = self.today - timedelta(days=start_ago_days)
        app = self.make_application(listing, tenant, start, term, 'approved', created_days_ago=start_ago_days + 7)
        contract = Contract.objects.create(
            application=app, listing=listing, tenant=tenant, owner=listing.property.owner, start_date=start,
            term_months=term, end_date=services.add_months(start, term) - timedelta(days=1),
            monthly_price=listing.price, deposit=listing.deposit, status=status,
            signed_at=self.now - timedelta(days=start_ago_days + 3))
        Contract.objects.filter(pk=contract.pk).update(created_at=self.now - timedelta(days=start_ago_days + 5))
        log_operation(contract, listing.property.owner, OperationLog.Action.CREATE, new_status='Ожидает подписания',
                      comment=f'По заявке №{app.pk}')
        OperationLog.objects.filter(object_id=contract.pk, content_type__model='contract').update(
            created_at=self.now - timedelta(days=start_ago_days + 5))
        log_operation(contract, tenant, OperationLog.Action.STATUS, old_status='Ожидает подписания',
                      new_status='Действует', comment='Договор подписан арендатором')
        OperationLog.objects.filter(object_id=contract.pk, content_type__model='contract',
                                    action='status').update(created_at=self.now - timedelta(days=start_ago_days + 3))
        return contract

    def settle_payments(self, contract, overdue_last=0):
        """Оплачивает платежи, срок которых прошёл; последние overdue_last остаются просроченными."""
        services.generate_payments(contract, today=contract.start_date - timedelta(days=3))
        due = list(contract.payments.filter(due_date__lt=self.today).order_by('due_date', 'kind'))
        for k, p in enumerate(due):
            if k >= len(due) - overdue_last:
                Payment.objects.filter(pk=p.pk).update(status='overdue')
                continue
            delay = random.choice([0, 0, 0, 1, 2, 5])
            paid_at = min(p.due_date + timedelta(days=delay), self.today)
            penalty = services.current_penalty(p, paid_at)
            Payment.objects.filter(pk=p.pk).update(status='paid', paid_at=paid_at, penalty=penalty,
                                                   confirmed_by=contract.owner)

    def build_listing(self, prop, scenario, price, tenant_iter):
        if scenario in ('active',):
            listing = self.make_listing(prop, price, 'rented', days_ago=random.randint(60, 200))
            tenant = self.next_tenant(tenant_iter)
            term = random.choice([6, 11, 12])
            contract = self.make_contract(listing, tenant, random.randint(40, 190), term, 'active')
            self.settle_payments(contract, overdue_last=1 if prop.address.startswith('ул. Дуки') else 0)
            if prop.address.startswith('ул. Ромашина'):
                self.settle_payments_extra_overdue(contract)
            self.make_application(listing, self.next_tenant(tenant_iter, (tenant,)), self.today + timedelta(days=15), 6,
                                  'rejected', created_days_ago=30)
        elif scenario == 'done':
            listing = self.make_listing(prop, price, 'published', days_ago=15)
            tenant = self.next_tenant(tenant_iter)
            contract = self.make_contract(listing, tenant, 260, 6, 'completed')
            self.settle_payments(contract)
        elif scenario == 'ended':
            listing = self.make_listing(prop, price, 'published', days_ago=10)
            tenant = self.next_tenant(tenant_iter)
            contract = self.make_contract(listing, tenant, 120, 12, 'terminated')
            self.settle_payments(contract)
            Payment.objects.filter(contract=contract, due_date__gt=self.today).update(status='cancelled')
            Contract.objects.filter(pk=contract.pk).update(
                terminated_at=self.now - timedelta(days=20), termination_reason='Арендатор переезжает в другой город',
                end_date=self.today - timedelta(days=20))
            log_operation(contract, tenant, OperationLog.Action.STATUS, old_status='Действует', new_status='Расторгнут',
                          comment='Арендатор переезжает в другой город')
        elif scenario == 'apps':
            listing = self.make_listing(prop, price, 'published', days_ago=random.randint(3, 25))
            used = []
            for status, ago in random.sample([('new', 2), ('new', 5), ('new', 1), ('rejected', 12), ('withdrawn', 8)],
                                             random.randint(2, 3)):
                tenant = self.next_tenant(tenant_iter, used)
                used.append(tenant)
                self.make_application(listing, tenant, listing.available_from + timedelta(days=random.randint(0, 10)),
                                      max(listing.min_term_months, random.choice([6, 12])), status, ago)
        elif scenario == 'pending':
            listing = self.make_listing(prop, price, 'published', days_ago=12)
            tenant = self.next_tenant(tenant_iter)
            start = self.today + timedelta(days=9)
            app = self.make_application(listing, tenant, start, 12, 'approved', created_days_ago=3)
            contract = Contract.objects.create(
                application=app, listing=listing, tenant=tenant, owner=prop.owner, start_date=start, term_months=12,
                end_date=services.add_months(start, 12) - timedelta(days=1), monthly_price=listing.price,
                deposit=listing.deposit)
            log_operation(contract, prop.owner, OperationLog.Action.CREATE, new_status='Ожидает подписания')
            notify(tenant, f'Заявка на «{listing}» одобрена. Подпишите договор {contract.number}.',
                   contract.get_absolute_url())
        elif scenario == 'review':
            self.make_listing(prop, price, 'review')
        elif scenario == 'draft':
            listing = self.make_listing(prop, price, 'draft')
            listing.moderator_comment = 'Уточните условия коммунальных платежей в описании.'
            listing.save()
        elif scenario == 'archived':
            self.make_listing(prop, price, 'archived', days_ago=90)

    def settle_payments_extra_overdue(self, contract):
        """Ещё один должник: последний платёж по договору просрочен."""
        last = contract.payments.filter(status='paid').order_by('-due_date').first()
        if last:
            Payment.objects.filter(pk=last.pk).update(status='overdue', paid_at=None, penalty=0, confirmed_by=None)

    def create_reviews(self):
        paid = Payment.objects.filter(kind='rent', status='paid').select_related('contract__listing__property',
                                                                                 'contract__tenant')
        done = set()
        for p in paid:
            key = (p.contract.tenant_id, p.contract.listing.property_id)
            if key in done or len(done) >= 7:
                continue
            done.add(key)
            rating = random.choice([5, 5, 4, 4, 3])
            review = PropertyReview.objects.create(tenant=p.contract.tenant, property=p.contract.listing.property,
                                                   rating=rating, text=REVIEWS[rating])
            PropertyReview.objects.filter(pk=review.pk).update(created_at=self.now - timedelta(days=random.randint(1, 60)))

    def create_favorites(self):
        published = list(Listing.objects.filter(status='published'))
        for tenant in self.tenants:
            for listing in random.sample(published, min(2, len(published))):
                Favorite.objects.get_or_create(user=tenant, listing=listing)
