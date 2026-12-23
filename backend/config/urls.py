from django.urls import include, path

urlpatterns = [
    path("api/v1/", include("api.urls")),
    path("api/", include("api.external.urls")),
    path("", include("core.urls")),
    path("", include("api.oldlinks")),
]

handler404 = "api.problems.not_found"
handler500 = "api.problems.server_error"
