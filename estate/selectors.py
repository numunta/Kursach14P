"""Запросы на чтение, используемые в нескольких представлениях."""
from django.db.models import Count, F, Q, Sum

from accounts.models import User

from .models import Application, Contract, Listing, Payment, Property

SORT_FIELDS = {
    '-published': [F('published_at').desc(nulls_last=True), '-pk'],
    'price': ['price', 'pk'],
    '-price': ['-price', 'pk'],
    'price_m2': ['price_m2', 'pk'],
    '-area': ['-property__area', 'pk'],
    '-rating': [F('rating').desc(nulls_last=True), '-pk'],
}


def listings_queryset():
    return Listing.objects.select_related('property__district', 'property__type', 'property__owner') \
        .prefetch_related('property__amenities').with_stats()


def filter_listings(data, user, qs=None):
    """Каталог объявлений: поиск и фильтрация по нескольким параметрам одновременно."""
    qs = qs if qs is not None else listings_queryset().published()
    q = (data.get('q') or '').strip()
    if q:
        qs = qs.filter(Q(title__icontains=q) | Q(property__address__icontains=q)
                       | Q(property__description__icontains=q) | Q(property__district__name__icontains=q))
    if data.get('district'):
        qs = qs.filter(property__district=data['district'])
    if data.get('type'):
        qs = qs.filter(property__type=data['type'])
    rooms = data.get('rooms')
    if rooms == '4':
        qs = qs.filter(property__rooms__gte=4)
    elif rooms not in (None, ''):
        qs = qs.filter(property__rooms=int(rooms))
    if data.get('price_min') is not None:
        qs = qs.filter(price__gte=data['price_min'])
    if data.get('price_max') is not None:
        qs = qs.filter(price__lte=data['price_max'])
    if data.get('area_min') is not None:
        qs = qs.filter(property__area__gte=data['area_min'])
    # все выбранные удобства должны присутствовать: по одному фильтру на каждое
    for amenity in data.get('amenities') or []:
        qs = qs.filter(property__amenities=amenity)
    if data.get('pets'):
        qs = qs.filter(pets_allowed=True)
    if data.get('utilities'):
        qs = qs.filter(utilities_included=True)
    if data.get('ready_by'):
        qs = qs.filter(available_from__lte=data['ready_by'])
    if data.get('favorites') and user.is_authenticated:
        qs = qs.filter(favorited_by__user=user)
    return qs.order_by(*SORT_FIELDS.get(data.get('sort') or '-published'))


def properties_for(user):
    qs = Property.objects.select_related('owner', 'district', 'type').annotate(
        listings_count=Count('listings', distinct=True),
        active_contracts=Count('listings__contracts', filter=Q(listings__contracts__status=Contract.Status.ACTIVE),
                               distinct=True))
    if not user.is_manager:
        qs = qs.filter(owner=user)
    return qs


def applications_for(user):
    qs = Application.objects.select_related('listing__property', 'tenant')
    if user.is_manager:
        return qs
    if user.is_owner:
        return qs.filter(listing__property__owner=user)
    return qs.filter(tenant=user)


def contracts_for(user):
    qs = Contract.objects.select_related('listing__property', 'tenant', 'owner')
    if user.is_manager:
        return qs
    if user.is_owner:
        return qs.filter(owner=user)
    return qs.filter(tenant=user)


def payments_for(user):
    qs = Payment.objects.select_related('contract__listing__property', 'contract__tenant', 'contract__owner')
    if user.is_manager:
        return qs
    if user.is_owner:
        return qs.filter(contract__owner=user)
    return qs.filter(contract__tenant=user)


def contract_balance(contract):
    """Сводка по платежам договора: начислено, оплачено, долг — одним запросом агрегатов."""
    return contract.payments.exclude(status=Payment.Status.CANCELLED).aggregate(
        charged=Sum('amount'),
        paid=Sum('amount', filter=Q(status=Payment.Status.PAID)),
        penalty=Sum('penalty', filter=Q(status=Payment.Status.PAID)),
        debt=Sum('amount', filter=Q(status=Payment.Status.OVERDUE)),
        overdue_count=Count('id', filter=Q(status=Payment.Status.OVERDUE)),
    )


def users_with_stats():
    return User.objects.annotate(
        properties_count=Count('properties', distinct=True),
        contracts_count=Count('contracts', distinct=True) + Count('owned_contracts', distinct=True),
    )
