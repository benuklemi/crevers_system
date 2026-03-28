from django.urls import path

from verifier import views

app_name = 'verifier'
urlpatterns = [
    path('', views.home, name='home'),
    path('dashboard/', views.dashboard, name='dashboard'), 
    path('manage/staff', views.manage, name='manage'),
     
    path('paper-upload', views.upload_paper,  name="upload_paper"),
    path('results/<int:id>/', views.results, name="results"),
    path('activity/', views.user_activity_log, name='activity_log'),
    
    path("progress/", views.progress_status, name="progress_status"),
    path("progress/<int:id>/", views.progress_status, name="progress_status"),

    path("download/<int:id>/", views.download_report, name="download_report"),
    
    path('team/', views.team, name='team'),
    path('projects/', views.projects, name='projects'),

]
