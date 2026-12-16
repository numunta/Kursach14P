from django import forms
from django.contrib.auth.forms import UserCreationForm

from .models import User


class PersonFieldsMixin:
    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if email and User.objects.filter(email__iexact=email).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Пользователь с таким e-mail уже зарегистрирован.')
        return email

    def clean_phone(self):
        phone = (self.cleaned_data.get('phone') or '').replace(' ', '').replace('-', '')
        if phone and User.objects.filter(phone=phone).exclude(pk=self.instance.pk).exists():
            raise forms.ValidationError('Этот телефон уже используется.')
        return phone


class RegisterForm(PersonFieldsMixin, UserCreationForm):
    """Регистрация арендатора или владельца. Менеджеров назначает администратор."""

    role = forms.ChoiceField(label='Я хочу', choices=[(User.Role.TENANT, 'снять недвижимость (арендатор)'),
                                                      (User.Role.OWNER, 'сдать недвижимость (владелец)')])

    class Meta:
        model = User
        fields = ['username', 'role', 'last_name', 'first_name', 'patronymic', 'email', 'phone']

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email', 'phone'):
            self.fields[name].required = True

    def save(self, commit=True):
        user = super().save(commit=False)
        user.role = self.cleaned_data['role']   # значение ограничено двумя вариантами в choices
        if commit:
            user.save()
        return user


class ProfileForm(PersonFieldsMixin, forms.ModelForm):
    class Meta:
        model = User
        fields = ['last_name', 'first_name', 'patronymic', 'email', 'phone', 'about', 'avatar']
        widgets = {'about': forms.Textarea(attrs={'rows': 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for name in ('last_name', 'first_name', 'email', 'phone'):
            self.fields[name].required = True
