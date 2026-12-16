from datetime import timedelta

from django.contrib import messages
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import PasswordChangeView
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.urls import reverse_lazy
from django.utils import timezone

from estate import services
from estate.models import Application, Contract, Favorite, Listing, Payment, Property
from estate.selectors import contracts_for

from .forms import ProfileForm, RegisterForm


def register(request):
    if request.user.is_authenticated:
        return redirect('accounts:cabinet')
    form = RegisterForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        user = form.save()
        login(request, user)
        messages.success(request, 'Регистрация прошла успешно.')
        return redirect('estate:listing_list' if user.is_tenant else 'estate:property_add')
    return render(request, 'accounts/register.html', {'form': form})


@login_required
def profile(request):
    form = ProfileForm(request.POST or None, request.FILES or None, instance=request.user)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Профиль сохранён.')
        return redirect('accounts:profile')
    return render(request, 'accounts/profile.html', {'form': form})


class PasswordChange(PasswordChangeView):
    template_name = 'estate/form.html'
    success_url = reverse_lazy('accounts:profile')
    extra_context = {'title': 'Смена пароля'}

    def form_valid(self, form):
        messages.success(self.request, 'Пароль изменён.')
        return super().form_valid(form)


@login_required
def cabinet(request):
    """Личный кабинет: содержимое зависит от роли."""
    services.refresh_all()
    user = request.user
    if user.is_manager:
        return _manager_cabinet(request)
    if user.is_owner:
        return _owner_cabinet(request)
    return _tenant_cabinet(request)


def _tenant_cabinet(request):
    user = request.user
    today = timezone.localdate()
    contracts = Contract.objects.filter(tenant=user, status__in=Contract.OPEN).select_related('listing__property')
    next_payments = Payment.objects.filter(contract__tenant=user, status__in=['pending', 'overdue']) \
        .select_related('contract__listing__property').order_by('due_date')[:6]
    for p in next_payments:
        p.live_penalty = services.current_penalty(p)
    return render(request, 'accounts/cabinet_tenant.html', {
        'contracts': contracts, 'next_payments': next_payments,
        'applications': Application.objects.filter(tenant=user, status='new').select_related('listing__property'),
        'finished': Contract.objects.filter(tenant=user, status__in=['completed', 'terminated'])
                                    .select_related('listing__property')[:5],
        'paid': Payment.objects.filter(contract__tenant=user, status='paid').aggregate(
            total=Sum('amount'), penalty=Sum('penalty')),
        'favorites': Favorite.objects.filter(user=user).count(),
        'notifications': user.notifications.filter(is_read=False)[:5],
    })


def _owner_cabinet(request):
    user = request.user
    today = timezone.localdate()
    month_start = today.replace(day=1)
    stats = Listing.objects.filter(property__owner=user).aggregate(
        draft=Count('id', filter=Q(status='draft')), review=Count('id', filter=Q(status='review')),
        published=Count('id', filter=Q(status='published')), rented=Count('id', filter=Q(status='rented')))
    to_confirm = Payment.objects.filter(contract__owner=user, status__in=['pending', 'overdue'],
                                        due_date__lte=today + timedelta(days=7)) \
        .select_related('contract__tenant', 'contract__listing__property').order_by('due_date')
    for p in to_confirm:
        p.live_penalty = services.current_penalty(p)
    return render(request, 'accounts/cabinet_owner.html', {
        'objects': Property.objects.filter(owner=user).count(), 'stats': stats,
        'new_applications': Application.objects.filter(listing__property__owner=user, status='new')
                                               .select_related('listing', 'tenant'),
        'contracts': Contract.objects.filter(owner=user, status__in=Contract.OPEN)
                                     .select_related('listing__property', 'tenant'),
        'to_confirm': to_confirm,
        'income_month': Payment.objects.filter(contract__owner=user, status='paid', paid_at__gte=month_start)
                                       .aggregate(rent=Sum('amount'), penalty=Sum('penalty')),
        'notifications': user.notifications.filter(is_read=False)[:5],
    })


def _manager_cabinet(request):
    user = request.user
    overdue = Payment.objects.filter(status='overdue').select_related('contract__tenant', 'contract__listing__property')
    return render(request, 'accounts/cabinet_manager.html', {
        'review': Listing.objects.filter(status='review').select_related('property__owner', 'property__district'),
        'overdue': overdue.order_by('due_date')[:10],
        'counts': {
            'free': Listing.objects.filter(status='published').count(),
            'rented': Listing.objects.filter(status='rented').count(),
            'contracts': Contract.objects.filter(status='active').count(),
            'overdue': overdue.count(),
            'applications': Application.objects.filter(status='new').count(),
        },
        'notifications': user.notifications.filter(is_read=False)[:5],
    })
