"""URL patterns for the Readux app"""

from django.urls import path
from django.contrib.staticfiles.urls import staticfiles_urlpatterns
from django.views.generic import RedirectView
from . import views, annotations
from .search import SearchManifestCanvas

to_volumeall = RedirectView.as_view(
    pattern_name="volumeall", permanent=True, query_string=True
)

urlpatterns = [
    path(
        "collection/<collection>/", views.CollectionDetail.as_view(), name="collection"
    ),
    # The volume's canonical page is page/all; these other forms redirect
    # there. "volume" is still reversed by templates as the volume's base URL.
    path("volume/<volume>", to_volumeall, name="volume"),
    path("volume/<volume>/", to_volumeall),
    path("volume/<volume>/page", to_volumeall),
    path("volume/<volume>/page/", to_volumeall),
    path("volume/<volume>/page/all/", to_volumeall),
    path("volume/<volume>/page/all", views.PageDetail.as_view(), name="volumeall"),
    # url for page altered to prevent conflict with Wagtail
    # TODO: find another way to resolve this conflict
    path("volume/<volume>/page/<page>", views.PageDetail.as_view(), name="page"),
    path("volume/<volume>/export", views.ExportOptions.as_view(), name="export"),
    path(
        "volume/<volume>/<filename>/export_download",
        views.ExportDownload.as_view(),
        name="export_download",
    ),
    path(
        "volume/<filename>/export_download_zip",
        views.ExportDownloadZip.as_view(),
        name="export_download_zip",
    ),
    path(
        "annotations/", annotations.Annotations.as_view(), name="post_user_annotations"
    ),
    path(
        "annotations/<username>/<volume>/list/<canvas>",
        annotations.Annotations.as_view(),
        name="user_annotations",
    ),
    # path(
    #     '<volume>/comments/<canvas>/<username>',
    #     annotations.WebAnnotations.as_view(),
    #     name='user_comments'
    # ),
    path(
        "annotations-crud/",
        annotations.AnnotationCrud.as_view(),
        name="crud_user_annotation",
    ),
    path("search/", views.VolumeSearchView.as_view(), name="search"),
    path(
        "_anno_count/<volume>/<page>",
        views.AnnotationCount.as_view(),
        name="_anno_count",
    ),
    path("search/volume/pages", SearchManifestCanvas.as_view(), name="search_pages"),
    path(
        "iiif/<version>/<vol>/annotations/<canvas>/<username>",
        annotations.Annotations.as_view(),
        name="user_comments",
    ),
    path(
        "annotation_count/<username>/<manifest>",
        annotations.AnnotationCountByCanvas.as_view(),
        name="annotation_count_by_canvas",
    ),
]
