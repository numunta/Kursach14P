from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.paginator import Paginator
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST

from accounts.models import User
from accounts.permissions import role_required

from . import services
from .forms import (AmenityForm, ApplicationForm, CommentForm, ConfirmPaymentForm, DistrictForm, ListingFilterForm,
                    ListingForm, LogFilterForm, OptionalCommentForm, PropertyForm, PropertyTypeForm, ReviewForm,
                    StatusFilterForm, UserFilterForm)
from .history import history_for, log_operation, snapshot
from .models import (Amenity, Application, Contract, District, Favorite, Listing, Notification, OperationLog,
                     Payment, Property, PropertyType)
from .selectors import (applications_for, contract_balance, contracts_for, filter_listings, listings_queryset,
                        payments_for, properties_for, users_with_stats)

Action = OperationLog.Action


# ---------------------------------------------------------------------------
# Вспомогательные функции
# ---------------------------------------------------------------------------

def paginate(request, queryset, per_page=10):
    return Paginator(queryset, per_page).get_page(request.GET.get('page'))


def redirect_back(request, default):
    nxt = request.POST.get('next') or request.GET.get('next')
    if nxt and url_has_allowed_host_and_scheme(nxt, {request.get_host()}, request.is_secure()):
        return redirect(nxt)
    return redirect(default)


def run_action(request, func, *args, success='', default='/'):
    """Выполняет бизнес-операцию и показывает результат или текст ошибки."""
    try:
        func(*args)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
    else:
        if success:
            messages.success(request, success)
    return redirect_back(request, default)


def flash_form_errors(request, form):
    for errors in form.errors.values():
        for e in errors:
            messages.error(request, e)


def edit_object(request, form_class, title, success_url, instance=None, success_message='Сохранено.',
                **form_kwargs):
    """Общая обработка формы создания/изменения с записью в журнал."""
    form = form_class(request.POST or None, request.FILES or None, instance=instance, **form_kwargs)
    if request.method == 'POST' and form.is_valid():
        is_new = form.instance.pk is None
        before = None if is_new else snapshot(type(form.instance).objects.get(pk=form.instance.pk))
        obj = form.save()
        log_operation(obj, request.user, Action.CREATE if is_new else Action.UPDATE, before=before)
        messages.success(request, success_message)
        return redirect(success_url(obj) if callable(success_url) else success_url)
    return render(request, 'estate/form.html', {'form': form, 'title': title})


def confirm_delete(request, obj, success_url, can_delete=True, reason=''):
    if not can_delete:
        messages.error(request, reason)
        return redirect(request.META.get('HTTP_REFERER') or success_url)
    if request.method == 'POST':
        with transaction.atomic():
            log_operation(obj, request.user, Action.DELETE)
            obj.delete()
        messages.success(request, f'«{obj}» удалено.')
        return redirect(success_url)
    return render(request, 'estate/confirm_delete.html', {'object': obj})


def require_listing_staff(user, listing):
    if not services.is_listing_staff(user, listing):
        raise PermissionDenied


# ---------------------------------------------------------------------------
# Главная и каталог
# ---------------------------------------------------------------------------

def home(request):
    published = listings_queryset().published()
    return render(request, 'estate/home.html', {
        'new': published.order_by('-published_at')[:6],
        'cheap': published.order_by('price_m2')[:5],
        'districts': District.objects.annotate(
            n=Count('properties__listings', filter=Q(properties__listings__status=Listing.Status.PUBLISHED)),
            avg_price=Avg('properties__listings__price', filter=Q(properties__listings__status='published'))),
        'counts': {'free': published.count(), 'rented': Listing.objects.filter(status='rented').count(),
                   'owners': User.objects.filter(role=User.Role.OWNER).count()},
    })


def listing_list(request):
    form = ListingFilterForm(request.GET or None)
    data = form.cleaned_data if form.is_valid() else {}
    return render(request, 'estate/listing_list.html', {
        'form': form, 'page': paginate(request, filter_listings(data, request.user), 8)})


def listing_detail(request, pk):
    listing = get_object_or_404(listings_queryset(), pk=pk)
    user = request.user
    is_staff = services.is_listing_staff(user, listing)
    if listing.status in (Listing.Status.DRAFT, Listing.Status.REVIEW, Listing.Status.ARCHIVED) and not is_staff:
        raise PermissionDenied
    prop = listing.property
    ctx = {'listing': listing, 'prop': prop, 'is_staff': is_staff,
           'reviews': paginate(request, prop.reviews.select_related('tenant'), 5),
           'rating': prop.reviews.aggregate(a=Avg('rating'), n=Count('id')),
           'similar': listings_queryset().published().filter(property__district=prop.district)
                                         .exclude(pk=listing.pk).order_by('price_m2')[:4]}
    if user.is_authenticated:
        ctx['is_favorite'] = Favorite.objects.filter(user=user, listing=listing).exists()
        if user.is_tenant:
            ctx['apply_form'] = ApplicationForm(listing=listing)
            ctx['my_application'] = listing.applications.filter(tenant=user).order_by('-created_at').first()
            ctx['review_form'] = ReviewForm() if services.can_review(user, prop) \
                and not prop.reviews.filter(tenant=user).exists() else None
    if is_staff:
        ctx['history'] = history_for(listing)[:15]
        ctx['comment_form'] = CommentForm()
        ctx['applications'] = listing.applications.select_related('tenant').order_by('status', '-created_at')
    return render(request, 'estate/listing_detail.html', ctx)


@login_required
def listing_manage(request):
    """Мои объявления (владелец) или все объявления (менеджер) с фильтром по статусу."""
    if request.user.is_tenant:
        raise PermissionDenied
    form = StatusFilterForm(request.GET or None, statuses=Listing.Status.choices)
    qs = listings_queryset()
    if not request.user.is_manager:
        qs = qs.filter(property__owner=request.user)
    if form.is_valid():
        if form.cleaned_data['status']:
            qs = qs.filter(status=form.cleaned_data['status'])
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(title__icontains=q) | Q(property__address__icontains=q))
    return render(request, 'estate/listing_manage.html', {
        'form': form, 'page': paginate(request, qs.order_by('status', '-created_at'), 15)})


@login_required
def listing_create(request, property_pk):
    prop = get_object_or_404(Property, pk=property_pk)
    if not (request.user.is_manager or prop.owner_id == request.user.pk):
        raise PermissionDenied
    return edit_object(request, ListingForm, f'Новое объявление: {prop}', lambda l: l.get_absolute_url(),
                       success_message='Объявление создано как черновик. Отправьте его на модерацию.', prop=prop)


@login_required
def listing_edit(request, pk):
    listing = get_object_or_404(Listing.objects.select_related('property'), pk=pk)
    require_listing_staff(request.user, listing)
    if listing.status not in (Listing.Status.DRAFT, Listing.Status.PUBLISHED):
        messages.error(request, 'Объявление на модерации, сдано или в архиве — изменить его нельзя.')
        return redirect(listing)
    return edit_object(request, ListingForm, f'Объявление «{listing}»', lambda l: l.get_absolute_url(),
                       instance=listing)


@login_required
def listing_delete(request, pk):
    listing = get_object_or_404(Listing.objects.select_related('property'), pk=pk)
    require_listing_staff(request.user, listing)
    used = listing.applications.exists() or listing.contracts.exists()
    return confirm_delete(request, listing, listing.property.get_absolute_url(),
                          can_delete=listing.status == Listing.Status.DRAFT and not used,
                          reason='Удалить можно только черновик без заявок и договоров — остальное переносите в архив.')


@require_POST
@login_required
def listing_submit(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    return run_action(request, services.submit_listing, listing, request.user,
                      success='Объявление отправлено на модерацию.', default=listing.get_absolute_url())


@require_POST
@role_required('manager')
def listing_approve(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    return run_action(request, services.approve_listing, listing, request.user,
                      success='Объявление опубликовано.', default=listing.get_absolute_url())


@require_POST
@role_required('manager')
def listing_reject(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    return run_action(request, services.reject_listing, listing, request.user, request.POST.get('comment', ''),
                      success='Объявление возвращено владельцу.', default=listing.get_absolute_url())


@require_POST
@login_required
def listing_archive(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    return run_action(request, services.archive_listing, listing, request.user,
                      success='Объявление перенесено в архив.', default=listing.get_absolute_url())


@require_POST
@login_required
def favorite_toggle(request, pk):
    listing = get_object_or_404(Listing, pk=pk, status__in=[Listing.Status.PUBLISHED, Listing.Status.RENTED])
    added = services.toggle_favorite(request.user, listing)
    messages.success(request, 'Добавлено в избранное.' if added else 'Убрано из избранного.')
    return redirect_back(request, listing.get_absolute_url())


@login_required
def favorite_list(request):
    qs = listings_queryset().filter(favorited_by__user=request.user).order_by('-favorited_by__created_at')
    return render(request, 'estate/favorite_list.html', {'page': paginate(request, qs, 10)})


# ---------------------------------------------------------------------------
# Объекты недвижимости
# ---------------------------------------------------------------------------

@role_required('owner', 'manager')
def property_list(request):
    q = request.GET.get('q', '').strip()
    qs = properties_for(request.user)
    if q:
        qs = qs.filter(Q(address__icontains=q) | Q(district__name__icontains=q))
    return render(request, 'estate/property_list.html', {
        'page': paginate(request, qs.order_by('address'), 15), 'q': q})


@login_required
def property_detail(request, pk):
    prop = get_object_or_404(Property.objects.select_related('owner', 'district', 'type'), pk=pk)
    user = request.user
    is_owner = prop.owner_id == user.pk
    # объект виден владельцу, менеджеру и всем, у кого есть по нему опубликованное объявление
    published = prop.listings.filter(status__in=[Listing.Status.PUBLISHED, Listing.Status.RENTED]).first()
    if not (is_owner or user.is_manager or published):
        raise PermissionDenied
    return render(request, 'estate/property_detail.html', {
        'prop': prop, 'is_owner': is_owner or user.is_manager,
        'listings': prop.listings.annotate(n_apps=Count('applications')).order_by('-created_at'),
        'reviews': paginate(request, prop.reviews.select_related('tenant'), 5),
        'rating': prop.reviews.aggregate(a=Avg('rating'), n=Count('id')),
    })


@role_required('owner')
def property_create(request):
    return edit_object(request, PropertyForm, 'Новый объект недвижимости', lambda p: p.get_absolute_url(),
                       success_message='Объект добавлен. Теперь создайте объявление.', owner=request.user)


@login_required
def property_edit(request, pk):
    prop = get_object_or_404(Property, pk=pk)
    if not (request.user.is_manager or prop.owner_id == request.user.pk):
        raise PermissionDenied
    return edit_object(request, PropertyForm, f'Объект: {prop}', lambda p: p.get_absolute_url(), instance=prop)


@login_required
def property_delete(request, pk):
    prop = get_object_or_404(Property, pk=pk)
    if not (request.user.is_manager or prop.owner_id == request.user.pk):
        raise PermissionDenied
    return confirm_delete(request, prop, '/properties/', can_delete=not Contract.objects.filter(
        listing__property=prop).exists(), reason='По объекту заключались договоры — удалять его нельзя.')


@require_POST
@role_required('tenant')
def review_add(request, pk):
    prop = get_object_or_404(Property, pk=pk)
    form = ReviewForm(request.POST)
    if not form.is_valid():
        flash_form_errors(request, form)
        return redirect_back(request, prop.get_absolute_url())
    return run_action(request, services.leave_review, request.user, prop, form.cleaned_data['rating'],
                      form.cleaned_data['text'], success='Спасибо за отзыв!', default=prop.get_absolute_url())


# ---------------------------------------------------------------------------
# Заявки
# ---------------------------------------------------------------------------

@require_POST
@role_required('tenant')
def application_apply(request, pk):
    listing = get_object_or_404(Listing, pk=pk)
    form = ApplicationForm(request.POST, listing=listing)
    if not form.is_valid():
        flash_form_errors(request, form)
        return redirect(listing)
    d = form.cleaned_data
    try:
        application = services.apply_for_listing(request.user, listing, d['desired_start'], d['term_months'],
                                                 d['residents'], d['message'])
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect(listing)
    messages.success(request, 'Заявка отправлена владельцу.')
    return redirect(application)


@login_required
def application_list(request):
    form = StatusFilterForm(request.GET or None, statuses=Application.Status.choices)
    qs = applications_for(request.user)
    if form.is_valid():
        if form.cleaned_data['status']:
            qs = qs.filter(status=form.cleaned_data['status'])
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(listing__property__address__icontains=q) | Q(tenant__last_name__icontains=q))
    elif not request.GET:
        pass
    return render(request, 'estate/application_list.html', {
        'form': form, 'page': paginate(request, qs.order_by('status', '-created_at'), 15)})


@login_required
def application_detail(request, pk):
    application = get_object_or_404(Application.objects.select_related('listing__property__owner', 'tenant'), pk=pk)
    user = request.user
    is_staff = services.is_listing_staff(user, application.listing)
    if not (is_staff or application.tenant_id == user.pk):
        raise PermissionDenied
    return render(request, 'estate/application_detail.html', {
        'a': application, 'listing': application.listing, 'is_staff': is_staff,
        'contract': getattr(application, 'contract', None), 'history': history_for(application),
        'reject_form': OptionalCommentForm()})


@require_POST
@login_required
def application_withdraw(request, pk):
    application = get_object_or_404(Application, pk=pk)
    return run_action(request, services.withdraw_application, application, request.user,
                      success='Заявка отозвана.', default=application.get_absolute_url())


@require_POST
@login_required
def application_reject(request, pk):
    application = get_object_or_404(Application.objects.select_related('listing__property'), pk=pk)
    return run_action(request, services.reject_application, application, request.user,
                      request.POST.get('comment', ''), success='Заявка отклонена.',
                      default=application.get_absolute_url())


@require_POST
@login_required
def application_approve(request, pk):
    application = get_object_or_404(Application.objects.select_related('listing__property'), pk=pk)
    try:
        contract = services.approve_application(application, request.user)
    except ValidationError as exc:
        for msg in exc.messages:
            messages.error(request, msg)
        return redirect(application)
    messages.success(request, f'Заявка одобрена, создан договор {contract.number}. Ожидается подпись арендатора.')
    return redirect(contract)


# ---------------------------------------------------------------------------
# Договоры и платежи
# ---------------------------------------------------------------------------

@login_required
def contract_list(request):
    services.refresh_all()
    form = StatusFilterForm(request.GET or None, statuses=Contract.Status.choices)
    qs = contracts_for(request.user)
    if form.is_valid():
        if form.cleaned_data['status']:
            qs = qs.filter(status=form.cleaned_data['status'])
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(listing__property__address__icontains=q) | Q(tenant__last_name__icontains=q)
                           | Q(owner__last_name__icontains=q))
    return render(request, 'estate/contract_list.html', {
        'form': form, 'page': paginate(request, qs.order_by('status', '-start_date'), 15)})


@login_required
def contract_detail(request, pk):
    contract = get_object_or_404(Contract.objects.select_related('listing__property__district', 'tenant', 'owner'), pk=pk)
    if not services.is_contract_party(request.user, contract):
        raise PermissionDenied
    services.refresh_all()
    contract.refresh_from_db()
    payments = list(contract.payments.order_by('due_date', 'kind'))
    for p in payments:
        p.live_penalty = services.current_penalty(p) if p.status in ('pending', 'overdue') else p.penalty
    return render(request, 'estate/contract_detail.html', {
        'c': contract, 'prop': contract.listing.property, 'payments': payments,
        'balance': contract_balance(contract), 'history': history_for(contract),
        'is_owner': request.user.pk == contract.owner_id or request.user.is_manager,
        'is_tenant': request.user.pk == contract.tenant_id,
        'pay_form': ConfirmPaymentForm(), 'reason_form': CommentForm(),
    })


@require_POST
@login_required
def contract_sign(request, pk):
    contract = get_object_or_404(Contract, pk=pk)
    return run_action(request, services.sign_contract, contract, request.user,
                      success='Договор подписан. Платежи сформированы.', default=contract.get_absolute_url())


@require_POST
@login_required
def contract_cancel(request, pk):
    contract = get_object_or_404(Contract, pk=pk)
    return run_action(request, services.cancel_contract, contract, request.user,
                      success='Договор отменён.', default=contract.get_absolute_url())


@require_POST
@login_required
def contract_terminate(request, pk):
    contract = get_object_or_404(Contract, pk=pk)
    return run_action(request, services.terminate_contract, contract, request.user,
                      request.POST.get('comment', ''), success='Договор расторгнут.',
                      default=contract.get_absolute_url())


@login_required
def payment_list(request):
    services.refresh_all()
    form = StatusFilterForm(request.GET or None, statuses=Payment.Status.choices)
    qs = payments_for(request.user)
    if form.is_valid():
        if form.cleaned_data['status']:
            qs = qs.filter(status=form.cleaned_data['status'])
        q = form.cleaned_data['q']
        if q:
            qs = qs.filter(Q(contract__listing__property__address__icontains=q)
                           | Q(contract__tenant__last_name__icontains=q))
    else:
        qs = qs.exclude(status=Payment.Status.CANCELLED)
    page = paginate(request, qs.order_by('due_date'), 20)
    for p in page:
        p.live_penalty = services.current_penalty(p) if p.status in ('pending', 'overdue') else p.penalty
    return render(request, 'estate/payment_list.html', {'form': form, 'page': page, 'pay_form': ConfirmPaymentForm()})


@require_POST
@login_required
def payment_confirm(request, pk):
    payment = get_object_or_404(Payment.objects.select_related('contract'), pk=pk)
    form = ConfirmPaymentForm(request.POST)
    if not form.is_valid():
        flash_form_errors(request, form)
        return redirect_back(request, payment.contract.get_absolute_url())
    return run_action(request, services.confirm_payment, payment, request.user, form.cleaned_data['paid_at'],
                      success='Получение платежа подтверждено.', default=payment.contract.get_absolute_url())


# ---------------------------------------------------------------------------
# Пользователи, справочники, журнал, уведомления
# ---------------------------------------------------------------------------

@role_required('manager')
def user_list(request):
    form = UserFilterForm(request.GET or None)
    qs = users_with_stats()
    if form.is_valid():
        d = form.cleaned_data
        if d['role']:
            qs = qs.filter(role=d['role'])
        if d['q']:
            qs = qs.filter(Q(last_name__icontains=d['q']) | Q(first_name__icontains=d['q'])
                           | Q(username__icontains=d['q']) | Q(phone__icontains=d['q']))
    return render(request, 'estate/user_list.html', {
        'form': form, 'page': paginate(request, qs.order_by('role', 'last_name'), 20)})


@login_required
def user_detail(request, pk):
    person = get_object_or_404(users_with_stats(), pk=pk)
    me = request.user
    related = Contract.objects.filter(Q(tenant=me, owner=person) | Q(owner=me, tenant=person)).exists()
    if not (me.is_manager or me.pk == person.pk or related):
        raise PermissionDenied
    return render(request, 'estate/user_detail.html', {
        'person': person,
        'properties': person.properties.select_related('district').all() if person.is_owner else [],
        'contracts': contracts_for(me).filter(Q(tenant=person) | Q(owner=person)).order_by('-start_date')[:20],
    })


DICTS = {'district': (District, DistrictForm, 'Районы', 'Район'),
         'type': (PropertyType, PropertyTypeForm, 'Типы недвижимости', 'Тип недвижимости'),
         'amenity': (Amenity, AmenityForm, 'Удобства', 'Удобство')}


@role_required('manager')
def dict_list(request):
    return render(request, 'estate/dict_list.html', {
        'districts': District.objects.annotate(n=Count('properties')),
        'types': PropertyType.objects.annotate(n=Count('properties')),
        'amenities': Amenity.objects.annotate(n=Count('properties')),
    })


@role_required('manager')
def dict_edit(request, kind, pk=None):
    if kind not in DICTS:
        raise PermissionDenied
    model, form_class, _, single = DICTS[kind]
    instance = get_object_or_404(model, pk=pk) if pk else None
    return edit_object(request, form_class, f'{single}: ' + ('изменение' if pk else 'новая запись'),
                       '/dictionaries/', instance=instance)


@role_required('manager')
def dict_delete(request, kind, pk):
    if kind not in DICTS:
        raise PermissionDenied
    model = DICTS[kind][0]
    obj = get_object_or_404(model, pk=pk)
    used = obj.properties.exists()
    return confirm_delete(request, obj, '/dictionaries/', can_delete=not used,
                          reason='Запись используется в объектах недвижимости — удалить её нельзя.')


@role_required('manager')
def log_list(request):
    form = LogFilterForm(request.GET or None)
    qs = OperationLog.objects.select_related('user', 'content_type')
    if form.is_valid():
        d = form.cleaned_data
        if d['model']:
            qs = qs.filter(content_type__model=d['model'])
        if d['action']:
            qs = qs.filter(action=d['action'])
        if d['user']:
            qs = qs.filter(Q(user__username__icontains=d['user']) | Q(user__last_name__icontains=d['user']))
    return render(request, 'estate/log_list.html', {'form': form, 'page': paginate(request, qs, 25)})


@role_required('manager')
def log_detail(request, pk):
    entry = get_object_or_404(OperationLog.objects.select_related('user', 'content_type'), pk=pk)
    obj = entry.obj
    return render(request, 'estate/log_detail.html', {
        'entry': entry, 'obj': obj,
        'timeline': OperationLog.objects.filter(content_type=entry.content_type, object_id=entry.object_id)
                                        .select_related('user'),
        'obj_url': obj.get_absolute_url() if obj is not None and hasattr(obj, 'get_absolute_url') else '',
    })


@login_required
def notification_list(request):
    if request.method == 'POST':
        request.user.notifications.filter(is_read=False).update(is_read=True)
        return redirect('estate:notifications')
    return render(request, 'estate/notifications.html', {
        'page': paginate(request, request.user.notifications.all(), 20)})


@login_required
def notification_open(request, pk):
    n = get_object_or_404(Notification, pk=pk, user=request.user)
    n.is_read = True
    n.save(update_fields=['is_read'])
    if n.url and url_has_allowed_host_and_scheme(n.url, {request.get_host()}):
        return redirect(n.url)
    return redirect('estate:notifications')
