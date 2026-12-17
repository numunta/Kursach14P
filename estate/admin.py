from django.contrib import admin, messages
from django.core.exceptions import ValidationError

from . import services
from .models import (Amenity, Application, Contract, District, Favorite, Listing, Notification, OperationLog,
                     Payment, Property, PropertyReview, PropertyType)


@admin.register(District)
class DistrictAdmin(admin.ModelAdmin):
    list_display = ('name', 'city')
    list_filter = ('city',)
    search_fields = ('name',)


@admin.register(PropertyType)
class PropertyTypeAdmin(admin.ModelAdmin):
    search_fields = ('name',)


@admin.register(Amenity)
class AmenityAdmin(admin.ModelAdmin):
    search_fields = ('name',)


class ListingInline(admin.TabularInline):
    model = Listing
    extra = 0
    fields = ('title', 'price', 'available_from', 'status')
    readonly_fields = ('status',)
    show_change_link = True


@admin.register(Property)
class PropertyAdmin(admin.ModelAdmin):
    list_display = ('address', 'owner', 'type', 'district', 'area', 'rooms', 'floor')
    list_filter = ('type', 'district')
    search_fields = ('address', 'owner__last_name')
    filter_horizontal = ('amenities',)
    autocomplete_fields = ('owner',)
    inlines = [ListingInline]


@admin.register(Listing)
class ListingAdmin(admin.ModelAdmin):
    list_display = ('title', 'property', 'price', 'deposit', 'available_from', 'status', 'published_at')
    list_filter = ('status', 'property__district', 'pets_allowed')
    search_fields = ('title', 'property__address')
    readonly_fields = ('status', 'published_at', 'created_at')
    actions = ['approve']

    @admin.action(description='Одобрить и опубликовать')
    def approve(self, request, queryset):
        for listing in queryset:
            try:
                services.approve_listing(listing, request.user)
            except ValidationError as exc:
                self.message_user(request, f'{listing}: {" ".join(exc.messages)}', messages.WARNING)


@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = ('listing', 'tenant', 'desired_start', 'term_months', 'status', 'created_at')
    list_filter = ('status',)
    search_fields = ('tenant__last_name', 'listing__title')
    readonly_fields = ('status', 'decided_at', 'created_at')


class PaymentInline(admin.TabularInline):
    model = Payment
    extra = 0
    fields = ('kind', 'due_date', 'amount', 'penalty', 'status', 'paid_at')
    readonly_fields = fields
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(Contract)
class ContractAdmin(admin.ModelAdmin):
    list_display = ('number', 'listing', 'tenant', 'owner', 'start_date', 'end_date', 'monthly_price', 'status')
    list_filter = ('status',)
    search_fields = ('tenant__last_name', 'owner__last_name', 'listing__property__address')
    readonly_fields = ('status', 'signed_at', 'terminated_at', 'created_at')
    inlines = [PaymentInline]


@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = ('contract', 'kind', 'due_date', 'amount', 'penalty', 'status', 'paid_at')
    list_filter = ('status', 'kind')
    date_hierarchy = 'due_date'
    readonly_fields = ('status', 'penalty', 'paid_at', 'confirmed_by')
    actions = ['confirm']

    @admin.action(description='Подтвердить получение (на сегодня)')
    def confirm(self, request, queryset):
        for payment in queryset:
            try:
                services.confirm_payment(payment, request.user)
            except ValidationError as exc:
                self.message_user(request, f'{payment}: {" ".join(exc.messages)}', messages.WARNING)


@admin.register(PropertyReview)
class PropertyReviewAdmin(admin.ModelAdmin):
    list_display = ('property', 'tenant', 'rating', 'created_at')
    list_filter = ('rating',)


admin.site.register(Favorite)


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = ('user', 'text', 'is_read', 'created_at')
    list_filter = ('is_read',)


@admin.register(OperationLog)
class OperationLogAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'user', 'action', 'content_type', 'object_repr', 'old_status', 'new_status')
    list_filter = ('action', 'content_type')
    search_fields = ('object_repr', 'comment')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
