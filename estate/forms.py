from datetime import timedelta

from django import forms
from django.conf import settings
from django.utils import timezone

from accounts.models import User

from .models import (Amenity, Application, Contract, District, Listing, OperationLog, Payment, Property,
                     PropertyReview, PropertyType)


class DateInput(forms.DateInput):
    input_type = 'date'

    def __init__(self, **kwargs):
        super().__init__(format='%Y-%m-%d', **kwargs)


# ---------------------------------------------------------------------------
# Справочники
# ---------------------------------------------------------------------------

class UniqueNameMixin:
    def clean_name(self):
        name = self.cleaned_data['name'].strip()
        qs = self._meta.model.objects.filter(name__iexact=name).exclude(pk=self.instance.pk)
        if hasattr(self, 'extra_filter'):
            qs = qs.filter(**self.extra_filter())
        if qs.exists():
            raise forms.ValidationError('Такая запись уже есть.')
        return name


class DistrictForm(UniqueNameMixin, forms.ModelForm):
    class Meta:
        model = District
        fields = ['city', 'name']

    def extra_filter(self):
        return {'city__iexact': (self.cleaned_data.get('city') or '').strip()}


class PropertyTypeForm(UniqueNameMixin, forms.ModelForm):
    class Meta:
        model = PropertyType
        fields = ['name']


class AmenityForm(UniqueNameMixin, forms.ModelForm):
    class Meta:
        model = Amenity
        fields = ['name']


# ---------------------------------------------------------------------------
# Объекты и объявления
# ---------------------------------------------------------------------------

class PropertyForm(forms.ModelForm):
    class Meta:
        model = Property
        fields = ['type', 'district', 'address', 'area', 'rooms', 'floor', 'floors_total', 'description',
                  'amenities', 'photo']
        widgets = {'description': forms.Textarea(attrs={'rows': 5}), 'amenities': forms.CheckboxSelectMultiple}

    def __init__(self, *args, owner=None, **kwargs):
        super().__init__(*args, **kwargs)
        if owner is not None and not self.instance.pk:
            self.instance.owner = owner

    def clean_address(self):
        address = ' '.join(self.cleaned_data['address'].split())
        if Property.objects.filter(address__iexact=address).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Объект с таким адресом уже есть в системе.')
        return address

    def clean_area(self):
        area = self.cleaned_data['area']
        if area > 2000:
            raise forms.ValidationError('Площадь больше 2000 м² — проверьте значение.')
        return area

    def clean(self):
        cleaned = super().clean()
        rooms, area = cleaned.get('rooms'), cleaned.get('area')
        # на комнату должно приходиться хотя бы 6 м²
        if rooms and area and area / rooms < 6:
            self.add_error('area', 'Слишком мало места для такого числа комнат (меньше 6 м² на комнату).')
        return cleaned


class ListingForm(forms.ModelForm):
    class Meta:
        model = Listing
        fields = ['title', 'price', 'deposit', 'min_term_months', 'available_from', 'utilities_included',
                  'pets_allowed', 'details']
        widgets = {'available_from': DateInput(), 'details': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, prop=None, **kwargs):
        super().__init__(*args, **kwargs)
        if prop is not None and not self.instance.pk:
            self.instance.property = prop

    def clean_available_from(self):
        value = self.cleaned_data['available_from']
        if 'available_from' in self.changed_data and value < timezone.localdate():
            raise forms.ValidationError('Дата не может быть в прошлом.')
        if value > timezone.localdate() + timedelta(days=365):
            raise forms.ValidationError('Не дальше чем через год.')
        return value

    def clean(self):
        cleaned = super().clean()
        prop = self.instance.property if self.instance.property_id else None
        # поле property не входит в форму, поэтому условное ограничение UNIQUE проверяем явно
        if prop is not None and not self.instance.pk and \
                Listing.objects.filter(property=prop).exclude(status=Listing.Status.ARCHIVED).exists():
            raise forms.ValidationError('По этому объекту уже есть объявление: измените его или перенесите в архив.')
        return cleaned


class ApplicationForm(forms.ModelForm):
    class Meta:
        model = Application
        fields = ['desired_start', 'term_months', 'residents', 'message']
        widgets = {'desired_start': DateInput(), 'message': forms.Textarea(attrs={'rows': 3})}

    def __init__(self, *args, listing=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.listing = listing
        if listing is not None:
            self.initial.setdefault('term_months', listing.min_term_months)
            self.initial.setdefault('desired_start', max(listing.available_from, timezone.localdate()))

    def clean(self):
        cleaned = super().clean()
        start, term = cleaned.get('desired_start'), cleaned.get('term_months')
        if self.listing is not None:
            if start and start < self.listing.available_from:
                self.add_error('desired_start', f'Объект свободен с {self.listing.available_from:%d.%m.%Y}.')
            if term and term < self.listing.min_term_months:
                self.add_error('term_months', f'Минимальный срок — {self.listing.min_term_months} мес.')
        if start and start < timezone.localdate():
            self.add_error('desired_start', 'Дата заселения не может быть в прошлом.')
        return cleaned


class ReviewForm(forms.ModelForm):
    rating = forms.TypedChoiceField(label='Оценка', coerce=int, choices=[(i, str(i)) for i in range(5, 0, -1)])

    class Meta:
        model = PropertyReview
        fields = ['rating', 'text']
        widgets = {'text': forms.Textarea(attrs={'rows': 3})}

    def clean_text(self):
        text = self.cleaned_data['text'].strip()
        if len(text) < 10:
            raise forms.ValidationError('Отзыв слишком короткий (минимум 10 символов).')
        return text


class CommentForm(forms.Form):
    comment = forms.CharField(label='Комментарий', widget=forms.Textarea(attrs={'rows': 2}), min_length=10,
                              max_length=300)


class OptionalCommentForm(forms.Form):
    comment = forms.CharField(label='Комментарий', required=False, max_length=300)


class ConfirmPaymentForm(forms.Form):
    paid_at = forms.DateField(label='Дата получения', widget=DateInput(), initial=timezone.localdate)

    def clean_paid_at(self):
        value = self.cleaned_data['paid_at']
        if value > timezone.localdate():
            raise forms.ValidationError('Дата не может быть в будущем.')
        return value


# ---------------------------------------------------------------------------
# Поиск и фильтрация
# ---------------------------------------------------------------------------

class ListingFilterForm(forms.Form):
    SORT = [('-published', 'новые'), ('price', 'дешевле'), ('-price', 'дороже'), ('price_m2', 'дешевле за м²'),
            ('-area', 'больше площадь'), ('-rating', 'по оценкам')]
    ROOMS = [('', 'любое'), ('0', 'студия'), ('1', '1'), ('2', '2'), ('3', '3'), ('4', '4 и больше')]

    q = forms.CharField(label='Поиск', required=False, widget=forms.TextInput(attrs={'placeholder': 'адрес, заголовок'}))
    district = forms.ModelChoiceField(label='Район', required=False, queryset=District.objects.all())
    type = forms.ModelChoiceField(label='Тип', required=False, queryset=PropertyType.objects.all())
    rooms = forms.ChoiceField(label='Комнат', required=False, choices=ROOMS)
    price_min = forms.DecimalField(label='Цена от', required=False, min_value=0)
    price_max = forms.DecimalField(label='до', required=False, min_value=0)
    area_min = forms.DecimalField(label='Площадь от, м²', required=False, min_value=0)
    amenities = forms.ModelMultipleChoiceField(label='Удобства', required=False, queryset=Amenity.objects.all(),
                                               widget=forms.CheckboxSelectMultiple)
    pets = forms.BooleanField(label='Можно с животными', required=False)
    utilities = forms.BooleanField(label='Коммунальные включены', required=False)
    ready_by = forms.DateField(label='Заселение до', required=False, widget=DateInput())
    favorites = forms.BooleanField(label='Только избранное', required=False)
    sort = forms.ChoiceField(label='Сортировка', required=False, choices=SORT)

    def clean(self):
        cleaned = super().clean()
        lo, hi = cleaned.get('price_min'), cleaned.get('price_max')
        if lo is not None and hi is not None and hi < lo:
            self.add_error('price_max', 'Максимальная цена меньше минимальной.')
        return cleaned


class StatusFilterForm(forms.Form):
    q = forms.CharField(label='Поиск', required=False)
    status = forms.ChoiceField(label='Статус', required=False, choices=[])

    def __init__(self, *args, statuses=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['status'].choices = [('', 'все')] + list(statuses)


class UserFilterForm(forms.Form):
    q = forms.CharField(label='ФИО, логин, телефон', required=False)
    role = forms.ChoiceField(label='Роль', required=False, choices=[('', 'все')] + list(User.Role.choices))


class LogFilterForm(forms.Form):
    MODEL_CHOICES = [('', 'Все'), ('listing', 'Объявления'), ('application', 'Заявки'), ('contract', 'Договоры'),
                     ('payment', 'Платежи')]
    model = forms.ChoiceField(label='Объект', required=False, choices=MODEL_CHOICES)
    action = forms.ChoiceField(label='Действие', required=False,
                               choices=[('', 'Все')] + list(OperationLog.Action.choices))
    user = forms.CharField(label='Пользователь', required=False)
