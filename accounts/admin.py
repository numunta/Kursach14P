from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin

from .models import User


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    list_display = ('username', 'last_name', 'first_name', 'role', 'phone', 'email', 'is_active')
    list_filter = ('role', 'is_active', 'is_staff')
    search_fields = ('username', 'last_name', 'first_name', 'phone', 'email')
    fieldsets = BaseUserAdmin.fieldsets + (
        ('Аренда', {'fields': ('role', 'patronymic', 'phone', 'about', 'avatar')}),
    )
    add_fieldsets = BaseUserAdmin.add_fieldsets + (('Аренда', {'fields': ('role', 'last_name', 'first_name', 'phone')}),)
