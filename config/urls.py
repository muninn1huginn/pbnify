from django.contrib import admin
from django.urls import path

admin.site.site_header = "Beautynet — керування мережею сайтів"
admin.site.site_title = "Beautynet"

urlpatterns = [
    path("admin/", admin.site.urls),
]
