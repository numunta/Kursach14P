from django.contrib.auth.models import AbstractUser
from django.db import models
from django.urls import reverse

from estate.validators import validate_image_size, validate_phone


class User(AbstractUser):
    """Пользователь системы. Роль определяет доступные функции."""

    class Role(models.TextChoices):
        TENANT = 'tenant', 'Арендатор'
        OWNER = 'owner', 'Владелец'
        MANAGER = 'manager', 'Менеджер'

    role = models.CharField('Роль', max_length=10, choices=Role.choices, default=Role.TENANT)
    patronymic = models.CharField('Отчество', max_length=150, blank=True)
    phone = models.CharField('Телефон', max_length=16, blank=True, validators=[validate_phone])
    about = models.TextField('О себе', blank=True, max_length=1000)
    avatar = models.ImageField('Фото', upload_to='avatars/', blank=True, validators=[validate_image_size])

    class Meta:
        verbose_name = 'Пользователь'
        verbose_name_plural = 'Пользователи'
        ordering = ['last_name', 'first_name']

    def __str__(self):
        return self.full_name or self.username

    @property
    def full_name(self):
        return ' '.join(p for p in [self.last_name, self.first_name, self.patronymic] if p)

    @property
    def short_name(self):
        initials = ''.join(f'{p[0]}.' for p in [self.first_name, self.patronymic] if p)
        return f'{self.last_name} {initials}'.strip() or self.username

    @property
    def is_tenant(self):
        return self.role == self.Role.TENANT

    @property
    def is_owner(self):
        return self.role == self.Role.OWNER

    @property
    def is_manager(self):
        # суперпользователь имеет все права менеджера
        return self.role == self.Role.MANAGER or self.is_superuser

    def get_absolute_url(self):
        return reverse('estate:user_detail', args=[self.pk])
