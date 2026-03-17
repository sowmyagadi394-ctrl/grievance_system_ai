from django.urls import path
from . import views

urlpatterns = [
    # Home
    path('', views.home_view, name='home'),

    # Auth
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),

    # Citizen
    path('submit-complaint/', views.submit_complaint_view, name='submit_complaint'),
    path('my-complaints/', views.my_complaints_view, name='my_complaints'),
    path('complaint/<uuid:pk>/', views.complaint_detail_view, name='complaint_detail'),
    path('notifications/', views.notifications_view, name='notifications'),

    # AI API
    path('api/predict/', views.predict_complaint_api, name='predict_api'),

    # Admin
    path('dashboard/', views.admin_dashboard_view, name='admin_dashboard'),
    path('admin-complaints/', views.admin_complaints_view, name='admin_complaints'),
    path('admin-complaint/<uuid:pk>/update/', views.admin_update_complaint_view, name='update_complaint'),
    path('admin-duplicates/', views.admin_duplicates_view, name='admin_duplicates'),
    path('admin-analytics/', views.admin_analytics_view, name='admin_analytics'),
]
