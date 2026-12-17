"""Бизнес-логика аренды недвижимости.

Все операции, меняющие состояние объявлений, заявок, договоров и платежей, собраны здесь.
При нарушении правила функции выбрасывают ValidationError с понятным сообщением,
при нехватке прав — PermissionDenied.
"""
import calendar
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.utils import timezone

from .history import log_operation, notify, notify_managers, snapshot
from .models import (Application, Contract, Favorite, Listing, OperationLog, Payment, PropertyReview)

Action = OperationLog.Action
CENT = Decimal('0.01')


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def add_months(day, months):
    """Дата через N месяцев; если в конечном месяце нет такого числа — последний день месяца."""
    month_index = day.month - 1 + months
    year = day.year + month_index // 12
    month = month_index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def money(value):
    return Decimal(value).quantize(CENT, rounding=ROUND_HALF_UP)


def _change_status(obj, new_status, user, comment='', **fields):
    """Меняет статус, сохраняет дополнительные поля и пишет запись в журнал со снимком прежнего состояния."""
    before = snapshot(obj)
    old_display = obj.get_status_display()
    obj.status = new_status
    for name, value in fields.items():
        setattr(obj, name, value)
    obj.save()
    log_operation(obj, user, Action.STATUS, old_status=old_display, new_status=obj.get_status_display(),
                  comment=comment, before=before)
    return obj


def is_listing_staff(user, listing):
    """Владелец объекта или менеджер."""
    return user.is_authenticated and (user.is_manager or listing.property.owner_id == user.pk)


def is_contract_party(user, contract):
    return user.is_authenticated and (user.is_manager or user.pk in (contract.tenant_id, contract.owner_id))


# ---------------------------------------------------------------------------
# Публикация объявления
# ---------------------------------------------------------------------------

def submit_listing(listing, user):
    if listing.property.owner_id != user.pk:
        raise PermissionDenied
    if listing.status != Listing.Status.DRAFT:
        raise ValidationError('На модерацию можно отправить только черновик.')
    prop = listing.property
    if not prop.photo:
        raise ValidationError('Добавьте фотографию объекта — без неё объявление не публикуется.')
    if len(prop.description.strip()) < 30:
        raise ValidationError('Опишите объект подробнее (не меньше 30 символов).')
    if listing.available_from < timezone.localdate() - timedelta(days=1):
        raise ValidationError('Дата «свободно с» уже прошла — обновите её.')
    try:
        with transaction.atomic():
            _change_status(listing, Listing.Status.REVIEW, user, 'Отправлено на модерацию')
    except IntegrityError:
        raise ValidationError('По этому объекту уже есть другое действующее объявление.')
    notify_managers(f'Объявление «{listing}» ожидает модерации.', listing.get_absolute_url())


def approve_listing(listing, manager):
    if not manager.is_manager:
        raise PermissionDenied
    if listing.status != Listing.Status.REVIEW:
        raise ValidationError('Объявление не находится на модерации.')
    _change_status(listing, Listing.Status.PUBLISHED, manager, 'Объявление одобрено',
                   published_at=timezone.now(), moderator_comment='')
    notify(listing.owner, f'Объявление «{listing}» опубликовано.', listing.get_absolute_url())


def reject_listing(listing, manager, comment):
    if not manager.is_manager:
        raise PermissionDenied
    if listing.status != Listing.Status.REVIEW:
        raise ValidationError('Объявление не находится на модерации.')
    if not comment or len(comment.strip()) < 10:
        raise ValidationError('Опишите замечания (не меньше 10 символов).')
    _change_status(listing, Listing.Status.DRAFT, manager, 'Возвращено на доработку',
                   moderator_comment=comment.strip())
    notify(listing.owner, f'Объявление «{listing}» возвращено на доработку: {comment}', listing.get_absolute_url())


def archive_listing(listing, user):
    if not is_listing_staff(user, listing):
        raise PermissionDenied
    if listing.status not in (Listing.Status.PUBLISHED, Listing.Status.DRAFT):
        raise ValidationError('В архив переносится только опубликованное объявление или черновик.')
    if listing.open_contract() is not None:
        raise ValidationError('По объявлению есть договор — сначала завершите или отмените его.')
    with transaction.atomic():
        _change_status(listing, Listing.Status.ARCHIVED, user, 'Перенесено в архив')
        # новые заявки по снятому с публикации объявлению больше не рассматриваются
        for app in listing.applications.filter(status=Application.Status.NEW):
            _change_status(app, Application.Status.REJECTED, user, 'Объявление снято с публикации',
                           response='Объявление снято с публикации', decided_at=timezone.now())
            notify(app.tenant, f'Объявление «{listing}» снято с публикации, заявка отклонена.',
                   app.get_absolute_url())


# ---------------------------------------------------------------------------
# Заявки на аренду
# ---------------------------------------------------------------------------

def apply_for_listing(tenant, listing, desired_start, term_months, residents=1, message=''):
    """Подача заявки арендатором со всеми проверками."""
    if not tenant.is_tenant:
        raise ValidationError('Подавать заявки могут только арендаторы.')
    if listing.status != Listing.Status.PUBLISHED:
        raise ValidationError('Объявление не принимает заявки: оно не опубликовано или объект уже сдан.')
    if listing.open_contract() is not None:
        raise ValidationError('По этому объекту уже оформляется договор.')
    today = timezone.localdate()
    if desired_start < today:
        raise ValidationError('Дата заселения не может быть в прошлом.')
    if desired_start < listing.available_from:
        raise ValidationError(f'Объект свободен с {listing.available_from:%d.%m.%Y}.')
    if desired_start > today + timedelta(days=180):
        raise ValidationError('Заявку можно подать не раньше чем за 180 дней до заселения.')
    if term_months < listing.min_term_months:
        raise ValidationError(f'Минимальный срок аренды — {listing.min_term_months} мес.')
    if term_months > settings.RENT_MAX_TERM_MONTHS:
        raise ValidationError(f'Максимальный срок аренды — {settings.RENT_MAX_TERM_MONTHS} мес.')
    with transaction.atomic():
        open_count = Application.objects.select_for_update().filter(
            tenant=tenant, status=Application.Status.NEW).count()
        if open_count >= settings.RENT_MAX_OPEN_APPLICATIONS:
            raise ValidationError(
                f'Нельзя иметь больше {settings.RENT_MAX_OPEN_APPLICATIONS} заявок на рассмотрении.')
        if Application.objects.filter(listing=listing, tenant=tenant, status=Application.Status.NEW).exists():
            raise ValidationError('Вы уже подали заявку на этот объект.')
        if Contract.objects.filter(tenant=tenant, status=Contract.Status.ACTIVE,
                                   start_date__lt=add_months(desired_start, term_months),
                                   end_date__gte=desired_start).exists():
            raise ValidationError('В выбранный период у вас уже действует другой договор аренды.')
        application = Application.objects.create(
            listing=listing, tenant=tenant, desired_start=desired_start, term_months=term_months,
            residents=residents, message=(message or '').strip())
    log_operation(application, tenant, Action.CREATE, new_status=application.get_status_display())
    notify(listing.owner, f'Новая заявка на «{listing}» от {tenant}.', application.get_absolute_url())
    return application


def withdraw_application(application, user):
    if application.tenant_id != user.pk:
        raise PermissionDenied
    if application.status != Application.Status.NEW:
        raise ValidationError('Отозвать можно только заявку, которая ещё на рассмотрении.')
    _change_status(application, Application.Status.WITHDRAWN, user, 'Отозвана арендатором',
                   decided_at=timezone.now())
    notify(application.listing.owner, f'{application.tenant} отозвал заявку на «{application.listing}».',
           application.get_absolute_url())


def reject_application(application, user, comment=''):
    if not is_listing_staff(user, application.listing):
        raise PermissionDenied
    if application.status != Application.Status.NEW:
        raise ValidationError('Отклонить можно только заявку, которая ещё на рассмотрении.')
    comment = (comment or '').strip() or 'Заявка отклонена владельцем'
    _change_status(application, Application.Status.REJECTED, user, comment, response=comment[:300],
                   decided_at=timezone.now())
    notify(application.tenant, f'Заявка на «{application.listing}» отклонена: {comment}',
           application.get_absolute_url())


def approve_application(application, user):
    """Одобрение заявки: создаётся договор, который арендатор должен подписать."""
    listing = application.listing
    if not is_listing_staff(user, listing):
        raise PermissionDenied
    with transaction.atomic():
        listing = Listing.objects.select_for_update().get(pk=listing.pk)
        application = Application.objects.get(pk=application.pk)
        if application.status != Application.Status.NEW:
            raise ValidationError('Одобрить можно только заявку, которая ещё на рассмотрении.')
        if listing.status != Listing.Status.PUBLISHED:
            raise ValidationError('Объявление не опубликовано — договор оформить нельзя.')
        if listing.open_contract() is not None:
            raise ValidationError('По объекту уже есть договор.')
        if application.desired_start < timezone.localdate():
            raise ValidationError('Желаемая дата заселения уже прошла — попросите арендатора подать заявку заново.')
        contract = Contract.objects.create(
            application=application, listing=listing, tenant=application.tenant, owner=listing.property.owner,
            start_date=application.desired_start, term_months=application.term_months,
            end_date=add_months(application.desired_start, application.term_months) - timedelta(days=1),
            monthly_price=listing.price, deposit=listing.deposit)
        _change_status(application, Application.Status.APPROVED, user, 'Заявка одобрена, создан договор',
                       decided_at=timezone.now())
    log_operation(contract, user, Action.CREATE, new_status=contract.get_status_display(),
                  comment=f'По заявке №{application.pk}')
    notify(application.tenant, f'Заявка на «{listing}» одобрена. Подпишите договор {contract.number}.',
           contract.get_absolute_url())
    return contract


# ---------------------------------------------------------------------------
# Договор и платежи
# ---------------------------------------------------------------------------

def generate_payments(contract, today=None):
    """Строит график платежей: залог и по одному платежу за каждый месяц аренды."""
    today = today or timezone.localdate()
    payments = []
    if contract.deposit > 0:
        due = min(contract.start_date, today + timedelta(days=settings.RENT_DEPOSIT_DAYS))
        payments.append(Payment(contract=contract, kind=Payment.Kind.DEPOSIT, due_date=due, amount=contract.deposit))
    for k in range(contract.term_months):
        start = add_months(contract.start_date, k)
        payments.append(Payment(contract=contract, kind=Payment.Kind.RENT, period_start=start, due_date=start,
                                amount=contract.monthly_price))
    Payment.objects.bulk_create(payments)
    return payments


def sign_contract(contract, user):
    """Арендатор подписывает договор: аренда начинается, строится график платежей."""
    if contract.tenant_id != user.pk:
        raise PermissionDenied
    with transaction.atomic():
        contract = Contract.objects.select_for_update().get(pk=contract.pk)
        if contract.status != Contract.Status.PENDING:
            raise ValidationError('Подписать можно только договор, который ожидает подписания.')
        today = timezone.localdate()
        if contract.start_date < today:
            raise ValidationError('Дата начала аренды уже прошла — договор нужно оформить заново.')
        _change_status(contract, Contract.Status.ACTIVE, user, 'Договор подписан арендатором',
                       signed_at=timezone.now())
        generate_payments(contract, today)
        listing = contract.listing
        _change_status(listing, Listing.Status.RENTED, user, f'Заключён договор {contract.number}')
        # остальные заявки на этот объект теряют смысл
        for app in listing.applications.filter(status=Application.Status.NEW):
            _change_status(app, Application.Status.REJECTED, user, 'Объект сдан другому арендатору',
                           response='Объект сдан другому арендатору', decided_at=timezone.now())
            notify(app.tenant, f'Объект «{listing}» сдан, ваша заявка отклонена.', app.get_absolute_url())
    notify(contract.owner, f'{contract.tenant} подписал договор {contract.number}.', contract.get_absolute_url())
    return contract


def cancel_contract(contract, user):
    """Отмена договора до подписания (владельцем или арендатором)."""
    if not is_contract_party(user, contract):
        raise PermissionDenied
    if contract.status != Contract.Status.PENDING:
        raise ValidationError('Отменить без расторжения можно только неподписанный договор.')
    _change_status(contract, Contract.Status.CANCELLED, user, 'Договор отменён до подписания')
    other = contract.owner if user.pk == contract.tenant_id else contract.tenant
    if other.pk != user.pk:
        notify(other, f'Договор {contract.number} отменён до подписания.', contract.get_absolute_url())


def terminate_contract(contract, user, reason):
    """Досрочное расторжение действующего договора."""
    if not is_contract_party(user, contract):
        raise PermissionDenied
    if contract.status != Contract.Status.ACTIVE:
        raise ValidationError('Расторгнуть можно только действующий договор.')
    reason = (reason or '').strip()
    if len(reason) < 10:
        raise ValidationError('Укажите причину расторжения (не меньше 10 символов).')
    today = timezone.localdate()
    with transaction.atomic():
        # будущие неоплаченные платежи отменяются; просроченные остаются долгом
        contract.payments.filter(status=Payment.Status.PENDING, due_date__gt=today).update(
            status=Payment.Status.CANCELLED)
        _change_status(contract, Contract.Status.TERMINATED, user, reason, terminated_at=timezone.now(),
                       termination_reason=reason[:300], end_date=max(today, contract.start_date + timedelta(days=1)))
        _free_listing(contract, user, f'Договор {contract.number} расторгнут')
    for other in {contract.tenant, contract.owner} - {user}:
        notify(other, f'Договор {contract.number} расторгнут: {reason}', contract.get_absolute_url())


def _free_listing(contract, user, comment):
    listing = Listing.objects.get(pk=contract.listing_id)
    if listing.status == Listing.Status.RENTED:
        _change_status(listing, Listing.Status.PUBLISHED, user, comment)


def current_penalty(payment, on_date=None):
    """Пеня по неоплаченному платежу на указанную дату: процент от суммы за каждый день просрочки."""
    on_date = on_date or timezone.localdate()
    days = (on_date - payment.due_date).days
    if days <= 0:
        return Decimal('0.00')
    return money(payment.amount * settings.RENT_PENALTY_PER_DAY * days)


def confirm_payment(payment, user, paid_at=None):
    """Владелец или менеджер подтверждает получение платежа. Пеня считается на дату оплаты."""
    contract = payment.contract
    if not (user.is_manager or contract.owner_id == user.pk):
        raise PermissionDenied
    paid_at = paid_at or timezone.localdate()
    if payment.status not in (Payment.Status.PENDING, Payment.Status.OVERDUE):
        raise ValidationError('Этот платёж уже оплачен или отменён.')
    if paid_at > timezone.localdate():
        raise ValidationError('Дата оплаты не может быть в будущем.')
    if contract.status not in (Contract.Status.ACTIVE, Contract.Status.COMPLETED, Contract.Status.TERMINATED):
        raise ValidationError('Договор не подписан.')
    if paid_at < contract.start_date - timedelta(days=settings.RENT_DEPOSIT_DAYS + 30):
        raise ValidationError('Дата оплаты слишком ранняя для этого договора.')
    penalty = current_penalty(payment, paid_at)
    _change_status(payment, Payment.Status.PAID, user, f'Оплата подтверждена, пеня {penalty}',
                   paid_at=paid_at, penalty=penalty, confirmed_by=user)
    notify(contract.tenant, f'Платёж за {payment.due_date:%d.%m.%Y} ({payment.total} руб.) подтверждён.',
           contract.get_absolute_url())
    return payment


def refresh_payments(today=None):
    """Неоплаченные платежи с истёкшим сроком получают статус «Просрочен». Возвращает число изменённых."""
    today = today or timezone.localdate()
    overdue = Payment.objects.filter(status=Payment.Status.PENDING, due_date__lt=today,
                                     contract__status__in=[Contract.Status.ACTIVE, Contract.Status.TERMINATED])
    changed = 0
    for payment in overdue.select_related('contract__tenant', 'contract__owner'):
        _change_status(payment, Payment.Status.OVERDUE, None, 'Срок оплаты истёк')
        notify(payment.contract.tenant, f'Платёж за {payment.due_date:%d.%m.%Y} просрочен.',
               payment.contract.get_absolute_url())
        changed += 1
    return changed


def refresh_contracts(today=None):
    """Договоры с истёкшим сроком завершаются, объект возвращается в продажу. Возвращает число договоров."""
    today = today or timezone.localdate()
    changed = 0
    for contract in Contract.objects.filter(status=Contract.Status.ACTIVE, end_date__lt=today) \
            .select_related('listing', 'tenant', 'owner'):
        with transaction.atomic():
            _change_status(contract, Contract.Status.COMPLETED, None, 'Срок договора истёк')
            _free_listing(contract, None, f'Договор {contract.number} завершён')
        notify(contract.tenant, f'Договор {contract.number} завершён. Вы можете оставить отзыв об объекте.',
               contract.get_absolute_url())
        notify(contract.owner, f'Договор {contract.number} завершён, объект свободен.', contract.get_absolute_url())
        changed += 1
    return changed


def refresh_all(today=None):
    return refresh_payments(today), refresh_contracts(today)


# ---------------------------------------------------------------------------
# Отзывы и избранное
# ---------------------------------------------------------------------------

def can_review(user, prop):
    """Отзыв об объекте оставляет арендатор, который по договору на этот объект оплатил хотя бы один месяц."""
    if not (user.is_authenticated and user.is_tenant):
        return False
    return Payment.objects.filter(contract__tenant=user, contract__listing__property=prop,
                                  kind=Payment.Kind.RENT, status=Payment.Status.PAID).exists()


def leave_review(user, prop, rating, text):
    if not can_review(user, prop):
        raise ValidationError('Отзыв можно оставить после оплаты хотя бы одного месяца аренды этого объекта.')
    try:
        with transaction.atomic():
            review = PropertyReview.objects.create(tenant=user, property=prop, rating=rating, text=text)
    except IntegrityError:
        raise ValidationError('Вы уже оставили отзыв об этом объекте.')
    notify(prop.owner, f'Новый отзыв об объекте «{prop}»: {rating}/5.', prop.get_absolute_url())
    return review


def toggle_favorite(user, listing):
    """Добавляет объявление в избранное или убирает его. Возвращает True, если добавлено."""
    deleted, _ = Favorite.objects.filter(user=user, listing=listing).delete()
    if deleted:
        return False
    Favorite.objects.create(user=user, listing=listing)
    return True
