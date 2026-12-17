from django.urls import path

from . import views

app_name = 'estate'

urlpatterns = [
    path('', views.home, name='home'),

    path('listings/', views.listing_list, name='listing_list'),
    path('listings/manage/', views.listing_manage, name='listing_manage'),
    path('listings/<int:pk>/', views.listing_detail, name='listing_detail'),
    path('listings/<int:pk>/edit/', views.listing_edit, name='listing_edit'),
    path('listings/<int:pk>/delete/', views.listing_delete, name='listing_delete'),
    path('listings/<int:pk>/submit/', views.listing_submit, name='listing_submit'),
    path('listings/<int:pk>/approve/', views.listing_approve, name='listing_approve'),
    path('listings/<int:pk>/reject/', views.listing_reject, name='listing_reject'),
    path('listings/<int:pk>/archive/', views.listing_archive, name='listing_archive'),
    path('listings/<int:pk>/favorite/', views.favorite_toggle, name='favorite_toggle'),
    path('listings/<int:pk>/apply/', views.application_apply, name='application_apply'),
    path('favorites/', views.favorite_list, name='favorite_list'),

    path('properties/', views.property_list, name='property_list'),
    path('properties/add/', views.property_create, name='property_add'),
    path('properties/<int:pk>/', views.property_detail, name='property_detail'),
    path('properties/<int:pk>/edit/', views.property_edit, name='property_edit'),
    path('properties/<int:pk>/delete/', views.property_delete, name='property_delete'),
    path('properties/<int:pk>/review/', views.review_add, name='review_add'),
    path('properties/<int:property_pk>/listings/add/', views.listing_create, name='listing_add'),

    path('applications/', views.application_list, name='application_list'),
    path('applications/<int:pk>/', views.application_detail, name='application_detail'),
    path('applications/<int:pk>/withdraw/', views.application_withdraw, name='application_withdraw'),
    path('applications/<int:pk>/approve/', views.application_approve, name='application_approve'),
    path('applications/<int:pk>/reject/', views.application_reject, name='application_reject'),

    path('contracts/', views.contract_list, name='contract_list'),
    path('contracts/<int:pk>/', views.contract_detail, name='contract_detail'),
    path('contracts/<int:pk>/sign/', views.contract_sign, name='contract_sign'),
    path('contracts/<int:pk>/cancel/', views.contract_cancel, name='contract_cancel'),
    path('contracts/<int:pk>/terminate/', views.contract_terminate, name='contract_terminate'),
    path('payments/', views.payment_list, name='payment_list'),
    path('payments/<int:pk>/confirm/', views.payment_confirm, name='payment_confirm'),

    path('users/', views.user_list, name='user_list'),
    path('users/<int:pk>/', views.user_detail, name='user_detail'),
    path('dictionaries/', views.dict_list, name='dict_list'),
    path('dictionaries/<str:kind>/add/', views.dict_edit, name='dict_add'),
    path('dictionaries/<str:kind>/<int:pk>/edit/', views.dict_edit, name='dict_edit'),
    path('dictionaries/<str:kind>/<int:pk>/delete/', views.dict_delete, name='dict_delete'),
    path('log/', views.log_list, name='log_list'),
    path('log/<int:pk>/', views.log_detail, name='log_detail'),
    path('notifications/', views.notification_list, name='notifications'),
    path('notifications/<int:pk>/', views.notification_open, name='notification_open'),
]
