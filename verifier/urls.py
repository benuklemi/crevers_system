from django.urls import path

from verifier import views

app_name = 'verifier'
urlpatterns = [
    path('', views.home, name='home'),
    path('manage/staff', views.manage, name='manage'),
    path('student', views.student, name='dashboard'),    
    path('paper-upload', views.upload_paper,  name="upload_paper"),
    path('results/<int:id>/', views.results, name="results"),
    
    path("progress/<int:id>/", views.progress_status, name="progress_status"),

    path("download/<int:id>/", views.download_report, name="download_report"),

]
