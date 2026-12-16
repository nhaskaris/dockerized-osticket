from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("api.urls")),
    path("", include("core.urls")),
]

handler404 = "api.problems.not_found"
handler500 = "api.problems.server_error"
