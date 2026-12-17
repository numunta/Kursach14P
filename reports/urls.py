from django.urls import path

from . import views

app_name = 'reports'

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('contracts.csv', views.export_contracts_csv, name='contracts_csv'),
]
