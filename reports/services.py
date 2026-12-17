"""Статистика и отчёты. Расчёты выполняются средствами ORM (annotate/aggregate/F/Q/Subquery)."""
from decimal import Decimal

from django.db.models import (Avg, Count, DecimalField, ExpressionWrapper, F, FloatField, IntegerField, Max, Min,
                              OuterRef, Q, Subquery, Sum, Value)
from django.db.models.functions import Coalesce, NullIf, TruncMonth

from accounts.models import User
from estate.models import Application, Contract, District, Listing, Payment, Property, PropertyType

ZERO = Value(Decimal('0'), output_field=DecimalField(max_digits=12, decimal_places=2))


def income_by_month(date_from, date_to):
    """Подтверждённые платежи по месяцам: аренда, залог, пеня."""
    paid = Payment.objects.filter(status=Payment.Status.PAID, paid_at__gte=date_from, paid_at__lte=date_to)
    return list(paid.annotate(month=TruncMonth('paid_at')).values('month').annotate(
        rent=Coalesce(Sum('amount', filter=Q(kind=Payment.Kind.RENT)), ZERO),
        deposit=Coalesce(Sum('amount', filter=Q(kind=Payment.Kind.DEPOSIT)), ZERO),
        penalty=Coalesce(Sum('penalty'), ZERO),
        count=Count('id')).order_by('month'))


def income_totals(date_from, date_to):
    paid = Payment.objects.filter(status=Payment.Status.PAID, paid_at__gte=date_from, paid_at__lte=date_to)
    return paid.aggregate(rent=Coalesce(Sum('amount', filter=Q(kind=Payment.Kind.RENT)), ZERO),
                          deposit=Coalesce(Sum('amount', filter=Q(kind=Payment.Kind.DEPOSIT)), ZERO),
                          penalty=Coalesce(Sum('penalty'), ZERO), count=Count('id'))


def district_stats():
    """По районам: объекты, свободные и сданные, средняя цена за м² и заполняемость."""
    price_m2 = ExpressionWrapper(F('properties__listings__price') / F('properties__area'),
                                 output_field=FloatField())
    return District.objects.annotate(
        objects=Count('properties', distinct=True),
        free=Count('properties__listings', filter=Q(properties__listings__status=Listing.Status.PUBLISHED),
                   distinct=True),
        rented=Count('properties__listings', filter=Q(properties__listings__status=Listing.Status.RENTED),
                     distinct=True),
        avg_price=Avg('properties__listings__price',
                      filter=Q(properties__listings__status__in=[Listing.Status.PUBLISHED, Listing.Status.RENTED])),
        avg_m2=Avg(price_m2, filter=Q(properties__listings__status__in=[Listing.Status.PUBLISHED,
                                                                         Listing.Status.RENTED])),
    ).annotate(
        occupancy=ExpressionWrapper(F('rented') * 100.0 / NullIf(F('free') + F('rented'), 0),
                                    output_field=FloatField()),
    ).order_by('-objects', 'name')


def type_stats():
    return PropertyType.objects.annotate(
        objects=Count('properties', distinct=True),
        avg_area=Avg('properties__area'),
        avg_price=Avg('properties__listings__price',
                      filter=Q(properties__listings__status__in=[Listing.Status.PUBLISHED, Listing.Status.RENTED])),
    ).filter(objects__gt=0).order_by('-objects')


def owner_stats(date_from, date_to):
    """Доход владельцев за период и текущая загрузка объектов (доход считается подзапросом)."""
    income = Payment.objects.filter(contract__owner=OuterRef('pk'), status=Payment.Status.PAID,
                                    paid_at__gte=date_from, paid_at__lte=date_to) \
        .values('contract__owner').annotate(s=Sum(F('amount') + F('penalty'))).values('s')
    return User.objects.filter(role=User.Role.OWNER).annotate(
        objects=Count('properties', distinct=True),
        rented=Count('properties__listings', filter=Q(properties__listings__status=Listing.Status.RENTED),
                     distinct=True),
        contracts_active=Count('owned_contracts', filter=Q(owned_contracts__status=Contract.Status.ACTIVE),
                               distinct=True),
        income=Coalesce(Subquery(income, output_field=DecimalField(max_digits=12, decimal_places=2)), ZERO),
    ).order_by('-income', 'last_name')


def debtors():
    """Должники: арендаторы с просроченными платежами, сумма долга, пеня к текущему моменту, самый старый долг."""
    return User.objects.filter(contracts__payments__status=Payment.Status.OVERDUE).annotate(
        debt=Sum('contracts__payments__amount', filter=Q(contracts__payments__status=Payment.Status.OVERDUE)),
        overdue_count=Count('contracts__payments', filter=Q(contracts__payments__status=Payment.Status.OVERDUE)),
        oldest=Min('contracts__payments__due_date', filter=Q(contracts__payments__status=Payment.Status.OVERDUE)),
    ).order_by('-debt')


def funnel(date_from, date_to):
    """Воронка: заявки по статусам и число заключённых договоров за период."""
    apps = Application.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
    totals = apps.aggregate(
        total=Count('id'), new=Count('id', filter=Q(status='new')), approved=Count('id', filter=Q(status='approved')),
        rejected=Count('id', filter=Q(status='rejected')), withdrawn=Count('id', filter=Q(status='withdrawn')))
    contracts = Contract.objects.filter(created_at__date__gte=date_from, created_at__date__lte=date_to)
    totals.update(contracts.aggregate(
        contracts=Count('id'), signed=Count('id', filter=~Q(status__in=['pending', 'cancelled'])),
        terminated=Count('id', filter=Q(status='terminated'))))
    totals['conversion'] = round(totals['signed'] * 100 / totals['total'], 1) if totals['total'] else None
    return totals


def occupancy():
    """Доля сданных объявлений среди опубликованных и сданных."""
    data = Listing.objects.aggregate(
        free=Count('id', filter=Q(status=Listing.Status.PUBLISHED)),
        rented=Count('id', filter=Q(status=Listing.Status.RENTED)),
        review=Count('id', filter=Q(status=Listing.Status.REVIEW)))
    active = data['free'] + data['rented']
    data['percent'] = round(data['rented'] * 100 / active, 1) if active else None
    return data


def top_properties(limit=8):
    """Объекты с наибольшим числом заявок и их средней оценкой."""
    rating = Property.objects.filter(pk=OuterRef('pk')).values('pk') \
        .annotate(a=Avg('reviews__rating')).values('a')
    return Property.objects.select_related('district').annotate(
        apps=Count('listings__applications', distinct=True),
        rating=Subquery(rating, output_field=FloatField()),
    ).filter(apps__gt=0).order_by('-apps', 'address')[:limit]


def contracts_for_export(date_from, date_to):
    return Contract.objects.filter(start_date__lte=date_to, end_date__gte=date_from) \
        .select_related('listing__property', 'tenant', 'owner').annotate(
            paid=Coalesce(Sum('payments__amount', filter=Q(payments__status=Payment.Status.PAID)), ZERO),
            debt=Coalesce(Sum('payments__amount', filter=Q(payments__status=Payment.Status.OVERDUE)), ZERO),
        ).order_by('start_date')
