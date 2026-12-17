import csv
from datetime import timedelta

from django import forms
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from accounts.permissions import role_required
from estate import services

from . import services as report_services


class PeriodForm(forms.Form):
    date_from = forms.DateField(label='С', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))
    date_to = forms.DateField(label='По', widget=forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d'))

    def clean(self):
        cleaned = super().clean()
        d1, d2 = cleaned.get('date_from'), cleaned.get('date_to')
        if d1 and d2 and d2 < d1:
            raise forms.ValidationError('Конечная дата раньше начальной.')
        if d1 and d2 and (d2 - d1).days > 731:
            raise forms.ValidationError('Период не больше двух лет.')
        return cleaned


def get_period(request):
    today = timezone.localdate()
    default = {'date_from': today - timedelta(days=180), 'date_to': today}
    bound = 'date_from' in request.GET or 'date_to' in request.GET
    form = PeriodForm(request.GET if bound else None, initial=default)
    if bound and form.is_valid():
        return form, form.cleaned_data['date_from'], form.cleaned_data['date_to']
    return form, default['date_from'], default['date_to']


@role_required('manager')
def dashboard(request):
    services.refresh_all()
    form, d1, d2 = get_period(request)
    today = timezone.localdate()
    debtors = list(report_services.debtors())
    for d in debtors:
        d.days = (today - d.oldest).days
    return render(request, 'reports/dashboard.html', {
        'form': form, 'date_from': d1, 'date_to': d2,
        'totals': report_services.income_totals(d1, d2), 'months': report_services.income_by_month(d1, d2),
        'districts': report_services.district_stats(), 'types': report_services.type_stats(),
        'owners': report_services.owner_stats(d1, d2), 'debtors': debtors,
        'funnel': report_services.funnel(d1, d2), 'occupancy': report_services.occupancy(),
        'top': report_services.top_properties(),
    })


@role_required('manager')
def export_contracts_csv(request):
    _, d1, d2 = get_period(request)
    response = HttpResponse(content_type='text/csv; charset=utf-8')
    response['Content-Disposition'] = f'attachment; filename="contracts_{d1}_{d2}.csv"'
    response.write('﻿')
    writer = csv.writer(response, delimiter=';')
    writer.writerow(['Договор', 'Объект', 'Арендатор', 'Владелец', 'Начало', 'Окончание', 'Плата в месяц',
                     'Статус', 'Оплачено', 'Долг'])
    for c in report_services.contracts_for_export(d1, d2):
        writer.writerow([c.number, c.listing.property.address, c.tenant.full_name, c.owner.full_name,
                         c.start_date.strftime('%d.%m.%Y'), c.end_date.strftime('%d.%m.%Y'), c.monthly_price,
                         c.get_status_display(), c.paid, c.debt])
    return response
