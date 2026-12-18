from django.urls import path

from . import views

urlpatterns = [
    path('', views.dashboard, name='dashboard'),
    path('students/', views.students, name='students'),
    path('projects/new/', views.project_create, name='project_create'),
    path('projects/<int:project_id>/', views.project_detail, name='project_detail'),
    path('projects/<int:project_id>/submit/', views.project_submit, name='project_submit'),
    path('projects/<int:project_id>/refresh/', views.project_refresh, name='project_refresh'),
]
