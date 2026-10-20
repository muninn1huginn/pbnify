from django.contrib import admin
from django.urls import path

admin.site.site_header = "Pbonica — beauty network"
admin.site.site_title = "Pbonica"

urlpatterns = [
    path("admin/", admin.site.urls),
]
