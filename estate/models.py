from django.conf import settings
from django.contrib.contenttypes.fields import GenericForeignKey
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.serializers.json import DjangoJSONEncoder
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Avg, Count, F, OuterRef, Q, Subquery
from django.urls import reverse
from django.utils import timezone

from .validators import validate_image_size

# в классах Listing и PropertyReview есть поле «property», которое закрывает встроенный декоратор
builtin_property = property


# ---------------------------------------------------------------------------
# Справочники
# ---------------------------------------------------------------------------

class District(models.Model):
    """Район города."""

    city = models.CharField('Город', max_length=100, default='Брянск')
    name = models.CharField('Район', max_length=100)

    class Meta:
        verbose_name = 'Район'
        verbose_name_plural = 'Районы'
        ordering = ['city', 'name']
        constraints = [models.UniqueConstraint(fields=['city', 'name'], name='unique_district')]

    def __str__(self):
        return f'{self.name} ({self.city})'


class PropertyType(models.Model):
    """Тип недвижимости: квартира, дом, офис и т. д."""

    name = models.CharField('Название', max_length=100, unique=True)

    class Meta:
        verbose_name = 'Тип недвижимости'
        verbose_name_plural = 'Типы недвижимости'
        ordering = ['name']

    def __str__(self):
        return self.name


class Amenity(models.Model):
    """Удобство: мебель, интернет, парковка и т. п."""

    name = models.CharField('Название', max_length=100, unique=True)

    class Meta:
        verbose_name = 'Удобство'
        verbose_name_plural = 'Удобства'
        ordering = ['name']

    def __str__(self):
        return self.name


# ---------------------------------------------------------------------------
# Объекты и объявления
# ---------------------------------------------------------------------------

class Property(models.Model):
    """Объект недвижимости владельца."""

    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='properties',
                              verbose_name='Владелец')
    type = models.ForeignKey(PropertyType, on_delete=models.PROTECT, related_name='properties',
                             verbose_name='Тип')
    district = models.ForeignKey(District, on_delete=models.PROTECT, related_name='properties',
                                 verbose_name='Район')
    address = models.CharField('Адрес', max_length=200, unique=True)
    area = models.DecimalField('Площадь, м²', max_digits=6, decimal_places=1,
                               validators=[MinValueValidator(5)])
    rooms = models.PositiveSmallIntegerField('Комнат', default=1, validators=[MaxValueValidator(20)],
                                             help_text='0 — студия или помещение без комнат.')
    floor = models.PositiveSmallIntegerField('Этаж', default=1, validators=[MinValueValidator(1)])
    floors_total = models.PositiveSmallIntegerField('Этажей в доме', default=5, validators=[MinValueValidator(1)])
    description = models.TextField('Описание', blank=True)
    amenities = models.ManyToManyField(Amenity, related_name='properties', blank=True, verbose_name='Удобства')
    photo = models.ImageField('Фото', upload_to='properties/', blank=True, validators=[validate_image_size])
    created_at = models.DateTimeField('Добавлен', auto_now_add=True)

    class Meta:
        verbose_name = 'Объект недвижимости'
        verbose_name_plural = 'Объекты недвижимости'
        ordering = ['address']
        constraints = [
            models.CheckConstraint(condition=Q(area__gt=0), name='property_area_positive'),
            models.CheckConstraint(condition=Q(floor__lte=F('floors_total')), name='property_floor_le_total'),
        ]

    def __str__(self):
        return self.address

    def get_absolute_url(self):
        return reverse('estate:property_detail', args=[self.pk])

    def clean(self):
        if self.floor and self.floors_total and self.floor > self.floors_total:
            raise ValidationError({'floor': 'Этаж не может быть больше числа этажей в доме.'})

    def rooms_display(self):
        return 'студия' if self.rooms == 0 else str(self.rooms)


class ListingQuerySet(models.QuerySet):
    def published(self):
        return self.filter(status=Listing.Status.PUBLISHED)

    def with_stats(self):
        """Цена за м², число заявок и средняя оценка объекта (подзапросом, чтобы не множить строки)."""
        rating = PropertyReview.objects.filter(property=OuterRef('property')).values('property') \
            .annotate(a=Avg('rating')).values('a')
        return self.annotate(
            price_m2=F('price') / F('property__area'),
            applications_count=Count('applications', distinct=True),
            rating=Subquery(rating, output_field=models.FloatField()),
        )


class Listing(models.Model):
    """Объявление о сдаче объекта. Публикуется после проверки менеджером."""

    class Status(models.TextChoices):
        DRAFT = 'draft', 'Черновик'
        REVIEW = 'review', 'На модерации'
        PUBLISHED = 'published', 'Опубликовано'
        RENTED = 'rented', 'Сдано'
        ARCHIVED = 'archived', 'В архиве'

    OPEN = [Status.REVIEW, Status.PUBLISHED, Status.RENTED]

    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='listings',
                                 verbose_name='Объект')
    title = models.CharField('Заголовок', max_length=150)
    price = models.DecimalField('Арендная плата в месяц, руб.', max_digits=10, decimal_places=2,
                                validators=[MinValueValidator(1)])
    deposit = models.DecimalField('Залог, руб.', max_digits=10, decimal_places=2, default=0,
                                  validators=[MinValueValidator(0)])
    min_term_months = models.PositiveSmallIntegerField('Минимальный срок, мес.', default=6,
                                                       validators=[MinValueValidator(1), MaxValueValidator(36)])
    available_from = models.DateField('Свободно с')
    utilities_included = models.BooleanField('Коммунальные услуги включены', default=False)
    pets_allowed = models.BooleanField('Можно с животными', default=False)
    details = models.TextField('Условия сдачи', blank=True)
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.DRAFT, db_index=True)
    moderator_comment = models.TextField('Замечания модератора', blank=True)
    created_at = models.DateTimeField('Создано', auto_now_add=True)
    published_at = models.DateTimeField('Опубликовано', null=True, blank=True)

    objects = ListingQuerySet.as_manager()

    class Meta:
        verbose_name = 'Объявление'
        verbose_name_plural = 'Объявления'
        ordering = ['-published_at', '-created_at']
        constraints = [
            # по одному объекту одновременно не больше одного «живого» объявления
            models.UniqueConstraint(fields=['property'], condition=Q(status__in=['review', 'published', 'rented']),
                                    name='one_open_listing_per_property'),
            models.CheckConstraint(condition=Q(price__gt=0), name='listing_price_positive'),
            models.CheckConstraint(condition=Q(deposit__gte=0), name='listing_deposit_not_negative'),
        ]

    def __str__(self):
        return self.title

    def get_absolute_url(self):
        return reverse('estate:listing_detail', args=[self.pk])

    @builtin_property
    def owner(self):
        return self.property.owner

    def clean(self):
        errors = {}
        if self.price and self.deposit and self.deposit > self.price * 3:
            errors['deposit'] = 'Залог не может превышать трёх месячных платежей.'
        if errors:
            raise ValidationError(errors)

    def open_contract(self):
        return self.contracts.filter(status__in=Contract.OPEN).first()


# ---------------------------------------------------------------------------
# Заявки, договоры, платежи
# ---------------------------------------------------------------------------

class Application(models.Model):
    """Заявка арендатора на аренду объекта."""

    class Status(models.TextChoices):
        NEW = 'new', 'На рассмотрении'
        APPROVED = 'approved', 'Одобрена'
        REJECTED = 'rejected', 'Отклонена'
        WITHDRAWN = 'withdrawn', 'Отозвана'

    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='applications',
                                verbose_name='Объявление')
    tenant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='applications',
                               verbose_name='Арендатор')
    desired_start = models.DateField('Желаемая дата заселения')
    term_months = models.PositiveSmallIntegerField('Срок аренды, мес.',
                                                   validators=[MinValueValidator(1), MaxValueValidator(36)])
    residents = models.PositiveSmallIntegerField('Число проживающих', default=1,
                                                 validators=[MinValueValidator(1), MaxValueValidator(10)])
    message = models.TextField('Сообщение владельцу', blank=True, max_length=1000)
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.NEW, db_index=True)
    response = models.CharField('Ответ владельца', max_length=300, blank=True)
    created_at = models.DateTimeField('Подана', auto_now_add=True)
    decided_at = models.DateTimeField('Рассмотрена', null=True, blank=True)

    class Meta:
        verbose_name = 'Заявка на аренду'
        verbose_name_plural = 'Заявки на аренду'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['listing', 'tenant'], condition=Q(status='new'),
                                    name='one_new_application_per_listing'),
        ]

    def __str__(self):
        return f'{self.tenant} → {self.listing}'

    def get_absolute_url(self):
        return reverse('estate:application_detail', args=[self.pk])


class Contract(models.Model):
    """Договор аренды."""

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает подписания'
        ACTIVE = 'active', 'Действует'
        COMPLETED = 'completed', 'Завершён'
        TERMINATED = 'terminated', 'Расторгнут'
        CANCELLED = 'cancelled', 'Отменён'

    OPEN = [Status.PENDING, Status.ACTIVE]

    application = models.OneToOneField(Application, on_delete=models.PROTECT, related_name='contract',
                                       verbose_name='Заявка')
    listing = models.ForeignKey(Listing, on_delete=models.PROTECT, related_name='contracts',
                                verbose_name='Объявление')
    tenant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='contracts',
                               verbose_name='Арендатор')
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='owned_contracts',
                              verbose_name='Арендодатель')
    start_date = models.DateField('Начало аренды')
    end_date = models.DateField('Окончание аренды')
    term_months = models.PositiveSmallIntegerField('Срок, мес.')
    monthly_price = models.DecimalField('Плата в месяц, руб.', max_digits=10, decimal_places=2)
    deposit = models.DecimalField('Залог, руб.', max_digits=10, decimal_places=2, default=0)
    status = models.CharField('Статус', max_length=12, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    signed_at = models.DateTimeField('Подписан', null=True, blank=True)
    terminated_at = models.DateTimeField('Расторгнут', null=True, blank=True)
    termination_reason = models.CharField('Причина расторжения', max_length=300, blank=True)
    created_at = models.DateTimeField('Создан', auto_now_add=True)

    class Meta:
        verbose_name = 'Договор аренды'
        verbose_name_plural = 'Договоры аренды'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['listing'], condition=Q(status__in=['pending', 'active']),
                                    name='one_open_contract_per_listing'),
            models.CheckConstraint(condition=Q(end_date__gt=F('start_date')), name='contract_end_after_start'),
            models.CheckConstraint(condition=Q(monthly_price__gt=0), name='contract_price_positive'),
        ]

    def __str__(self):
        return f'Договор {self.number}'

    @property
    def number(self):
        return f'АР-{self.start_date.year}-{self.pk:05d}' if self.pk else 'АР-новый'

    def get_absolute_url(self):
        return reverse('estate:contract_detail', args=[self.pk])

    @property
    def is_open(self):
        return self.status in self.OPEN

    @property
    def total_rent(self):
        return self.monthly_price * self.term_months

    def days_left(self):
        if self.status != self.Status.ACTIVE:
            return None
        return max((self.end_date - timezone.localdate()).days, 0)


class PaymentQuerySet(models.QuerySet):
    def unpaid(self):
        return self.filter(status__in=[Payment.Status.PENDING, Payment.Status.OVERDUE])


class Payment(models.Model):
    """Платёж по договору: залог или арендная плата за месяц."""

    class Kind(models.TextChoices):
        DEPOSIT = 'deposit', 'Залог'
        RENT = 'rent', 'Аренда'

    class Status(models.TextChoices):
        PENDING = 'pending', 'Ожидает оплаты'
        OVERDUE = 'overdue', 'Просрочен'
        PAID = 'paid', 'Оплачен'
        CANCELLED = 'cancelled', 'Отменён'

    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='payments',
                                 verbose_name='Договор')
    kind = models.CharField('Вид', max_length=10, choices=Kind.choices, default=Kind.RENT)
    period_start = models.DateField('Начало периода', null=True, blank=True)
    due_date = models.DateField('Срок оплаты')
    amount = models.DecimalField('Сумма, руб.', max_digits=10, decimal_places=2)
    penalty = models.DecimalField('Пеня, руб.', max_digits=10, decimal_places=2, default=0)
    status = models.CharField('Статус', max_length=10, choices=Status.choices, default=Status.PENDING,
                              db_index=True)
    paid_at = models.DateField('Дата оплаты', null=True, blank=True)
    confirmed_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name='+', verbose_name='Подтвердил получение')

    objects = PaymentQuerySet.as_manager()

    class Meta:
        verbose_name = 'Платёж'
        verbose_name_plural = 'Платежи'
        ordering = ['contract', 'due_date', 'kind']
        constraints = [
            models.UniqueConstraint(fields=['contract', 'kind', 'due_date'], name='unique_payment_per_due_date'),
            models.CheckConstraint(condition=Q(amount__gt=0), name='payment_amount_positive'),
            models.CheckConstraint(condition=Q(penalty__gte=0), name='payment_penalty_not_negative'),
        ]

    def __str__(self):
        return f'{self.get_kind_display()} {self.due_date:%d.%m.%Y} — {self.amount}'

    @property
    def total(self):
        return self.amount + self.penalty


# ---------------------------------------------------------------------------
# Избранное, отзывы, уведомления, журнал
# ---------------------------------------------------------------------------

class Favorite(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='favorites',
                             verbose_name='Пользователь')
    listing = models.ForeignKey(Listing, on_delete=models.CASCADE, related_name='favorited_by',
                                verbose_name='Объявление')
    created_at = models.DateTimeField('Добавлено', auto_now_add=True)

    class Meta:
        verbose_name = 'Избранное'
        verbose_name_plural = 'Избранное'
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['user', 'listing'], name='unique_favorite')]

    def __str__(self):
        return f'{self.user}: {self.listing}'


class PropertyReview(models.Model):
    """Отзыв арендатора об объекте. Оставить может только тот, кто платил за аренду."""

    tenant = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='reviews',
                               verbose_name='Арендатор')
    property = models.ForeignKey(Property, on_delete=models.CASCADE, related_name='reviews', verbose_name='Объект')
    rating = models.PositiveSmallIntegerField('Оценка', validators=[MinValueValidator(1), MaxValueValidator(5)])
    text = models.TextField('Отзыв', max_length=2000)
    created_at = models.DateTimeField('Создан', auto_now_add=True)

    class Meta:
        verbose_name = 'Отзыв об объекте'
        verbose_name_plural = 'Отзывы об объектах'
        ordering = ['-created_at']
        constraints = [
            models.UniqueConstraint(fields=['tenant', 'property'], name='one_review_per_property'),
            models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='property_rating_1_5'),
        ]

    def __str__(self):
        return f'{self.tenant} об «{self.property}»: {self.rating}'


class Notification(models.Model):
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications',
                             verbose_name='Получатель')
    text = models.CharField('Текст', max_length=300)
    url = models.CharField('Ссылка', max_length=200, blank=True)
    is_read = models.BooleanField('Прочитано', default=False)
    created_at = models.DateTimeField('Создано', auto_now_add=True)

    class Meta:
        verbose_name = 'Уведомление'
        verbose_name_plural = 'Уведомления'
        ordering = ['-created_at']

    def __str__(self):
        return self.text


class OperationLog(models.Model):
    """Журнал операций: кто, когда и что изменил; хранит снимок состояния объекта до изменения."""

    class Action(models.TextChoices):
        CREATE = 'create', 'Создание'
        UPDATE = 'update', 'Изменение'
        STATUS = 'status', 'Смена статуса'
        DELETE = 'delete', 'Удаление'

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, verbose_name='Тип объекта')
    object_id = models.PositiveBigIntegerField('ID объекта')
    obj = GenericForeignKey('content_type', 'object_id')
    object_repr = models.CharField('Объект', max_length=200)
    action = models.CharField('Действие', max_length=10, choices=Action.choices)
    old_status = models.CharField('Старый статус', max_length=30, blank=True)
    new_status = models.CharField('Новый статус', max_length=30, blank=True)
    snapshot = models.JSONField('Предыдущее состояние', encoder=DjangoJSONEncoder, default=dict, blank=True)
    comment = models.CharField('Комментарий', max_length=255, blank=True)
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
                             related_name='operations', verbose_name='Пользователь')
    created_at = models.DateTimeField('Время', auto_now_add=True, db_index=True)

    class Meta:
        verbose_name = 'Запись журнала'
        verbose_name_plural = 'Журнал операций'
        ordering = ['-created_at', '-pk']
        indexes = [models.Index(fields=['content_type', 'object_id'])]

    def __str__(self):
        return f'{self.get_action_display()}: {self.object_repr}'
