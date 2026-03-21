from django.contrib import admin
from django.urls import include, path

from verifier.views import redirect_after_login

from django.core.management import call_command
from django.http import HttpResponse

def run_migrations(request):
    call_command("migrate", "axes")
    return HttpResponse("Axes migrated successfully")


urlpatterns = [
    
    path("migrate-axes/", run_migrations),
    path("admin/", admin.site.urls),
    path("ckeditor5/", include('django_ckeditor_5.urls')),
    path('accounts/', include('allauth.urls')),
    
    path('', include('verifier.urls')),
    path("redirect-after-login/", redirect_after_login,
         name="redirect_after_login"),
    
    
]
