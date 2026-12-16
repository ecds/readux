"""Tests for the import_manifest management command.

The default test database plays the source (e.g. staging) and the
copy_target database plays the instance being copied into.
"""

from io import StringIO
from django.contrib.contenttypes.models import ContentType
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase
from apps.iiif.annotations.models import Annotation
from apps.iiif.annotations.tests.factories import AnnotationFactory
from apps.iiif.canvases.models import Canvas
from apps.iiif.canvases.tests.factories import CanvasFactory
from apps.iiif.kollections.models import Collection
from apps.iiif.kollections.tests.factories import CollectionFactory
from apps.iiif.manifests.models import (
    ImageServer,
    Language,
    Manifest,
    Note,
    RelatedLink,
    ValueByLanguage,
)
from apps.readux.models import UserAnnotation
from apps.readux.tests.factories import UserAnnotationFactory
from apps.users.models import User
from apps.users.tests.factories import UserFactory
from .factories import EmptyManifestFactory, ImageServerFactory

TARGET = "copy_target"
SERVER_BASE = "https://images.example.org/iiif/3"


def run(*pids, **options):
    out, err = StringIO(), StringIO()
    call_command(
        "import_manifest",
        *pids,
        source_db="default",
        database=TARGET,
        stdout=out,
        stderr=err,
        **options,
    )
    return out.getvalue(), err.getvalue()


def target_manifest():
    """A manifest on the target. bulk_create skips Manifest.save(), which
    would try to index it from the default database."""
    manifest = Manifest(pid="other")
    Manifest.objects.using(TARGET).bulk_create([manifest])
    return manifest


def rows(model, alias, exclude=(), **filters):
    """Every column of the matching rows, as stored."""
    return [
        {key: value for key, value in row.items() if key not in exclude}
        for row in model.objects.using(alias).filter(**filters).order_by("pk").values()
    ]


class ImportManifestTest(TestCase):
    databases = {"default", TARGET}

    def setUp(self):
        # Source rows.
        self.ocr_user = UserFactory.create(username="ocr", name="OCR")
        self.image_server = ImageServerFactory.create(server_base=SERVER_BASE)
        self.language = Language.objects.create(code="xx", name="Testish")
        self.collection = CollectionFactory.create(pid="col1", label="Test Collection")

        # Matching rows on the target, created separately so their ids
        # differ from the source's and every reference has to be mapped.
        User.objects.using(TARGET).create(username="someone-else")
        self.target_ocr_user = User.objects.using(TARGET).create(username="ocr")
        self.target_image_server = ImageServer.objects.using(TARGET).create(
            server_base=f"{SERVER_BASE}/"
        )
        Language.objects.using(TARGET).create(code="yy", name="Other")
        self.target_language = Language.objects.using(TARGET).create(
            code="xx", name="Testish"
        )
        # bulk_create because IiifBase.save() checks the default database
        # for duplicate pids and would rename this one.
        self.target_collection = Collection(pid="col1", label="Test Collection")
        Collection.objects.using(TARGET).bulk_create([self.target_collection])

    def build_source(self, pid):
        manifest = EmptyManifestFactory.create(
            pid=pid,
            image_server=self.image_server,
            author="Some Author",
            attribution="Some Library",
            logo_url="https://example.org/logo.png",
            published_date_edtf="1898",
        )
        manifest.languages.add(self.language)
        manifest.collections.add(self.collection)
        Note.objects.create(manifest=manifest, label="A note")
        link = RelatedLink.objects.create(manifest=manifest, link="https://example.org/data")
        ValueByLanguage.objects.create(content_object=link, language="en", content="Data")
        for position in range(1, 4):
            canvas = CanvasFactory.create(
                manifest=manifest,
                pid=f"{pid}-{position}",
                position=position,
                image_server=self.image_server,
                ocr_file_path=f"/ocr_files/{pid}/{pid}-{position}.xml",
                default_ocr="line",
                ocr_offset=position * 10,
            )
            for order in range(1, 4):
                AnnotationFactory.create(
                    canvas=canvas,
                    owner=self.ocr_user,
                    order=order,
                    content=f"word{position}-{order}",
                )
        UserAnnotationFactory.create(canvas=manifest.canvas_set.first())
        # A curator-chosen start page, not the first one.
        manifest.start_canvas = manifest.canvas_set.get(position=2)
        manifest.save()
        return manifest

    def test_copies_every_column_and_maps_references(self):
        manifest = self.build_source("vol1")

        out, err = run("vol1")

        assert "Imported vol1: 3 canvases, 9 OCR annotations." in out
        assert err == ""

        mapped = ("image_server_id",)
        assert rows(Manifest, TARGET, exclude=mapped, pk=manifest.pk) == rows(
            Manifest, "default", exclude=mapped, pk=manifest.pk
        )
        copy = Manifest.objects.using(TARGET).get(pk=manifest.pk)
        assert copy.image_server_id == self.target_image_server.pk
        assert copy.start_canvas.pid == "vol1-2"
        assert list(copy.languages.values_list("pk", flat=True)) == [self.target_language.pk]
        assert list(copy.collections.values_list("pk", flat=True)) == [
            self.target_collection.pk
        ]

        assert rows(Canvas, TARGET, exclude=mapped, manifest=manifest.pk) == rows(
            Canvas, "default", exclude=mapped, manifest=manifest.pk
        )
        assert set(
            Canvas.objects.using(TARGET).values_list("image_server_id", flat=True)
        ) == {self.target_image_server.pk}

        ocr = {"canvas__manifest": manifest.pk}
        assert rows(Annotation, TARGET, exclude=("owner_id",), **ocr) == rows(
            Annotation, "default", exclude=("owner_id",), **ocr
        )
        assert set(
            Annotation.objects.using(TARGET).values_list("owner_id", flat=True)
        ) == {self.target_ocr_user.pk}

        assert rows(Note, TARGET, exclude=("id",)) == rows(
            Note, "default", exclude=("id",), manifest=manifest.pk
        )
        assert rows(RelatedLink, TARGET) == rows(RelatedLink, "default", manifest=manifest.pk)
        label = ValueByLanguage.objects.using(TARGET).get()
        assert label.content == "Data"
        assert label.content_type_id == (
            ContentType.objects.db_manager(TARGET).get_for_model(RelatedLink).pk
        )
        assert label.object_id == RelatedLink.objects.get(manifest=manifest).pk

        assert UserAnnotation.objects.using(TARGET).count() == 0

    def test_skips_a_pid_that_already_exists(self):
        self.build_source("vol1")
        run("vol1")

        out, err = run("vol1")

        assert "Skipping vol1: a manifest with this pid already exists." in err
        assert out == ""
        assert Canvas.objects.using(TARGET).count() == 3

    def test_skips_a_pid_missing_from_the_source(self):
        _out, err = run("nope")

        assert "Skipping nope: not found in the source database" in err

    def test_skips_when_a_canvas_pid_already_exists(self):
        self.build_source("vol1")
        other = target_manifest()
        Canvas.objects.using(TARGET).bulk_create(
            [Canvas(pid="vol1-2", manifest=other, position=1)]
        )

        _out, err = run("vol1")

        assert "canvas pid(s) already exist here: vol1-2" in err
        assert not Manifest.objects.using(TARGET).filter(pid="vol1").exists()

    def test_skips_without_a_matching_image_server_unless_one_is_passed(self):
        self.build_source("vol1")
        self.target_image_server.server_base = "https://elsewhere.example.org/iiif/3"
        self.target_image_server.save(using=TARGET)

        _out, err = run("vol1")
        assert f"no ImageServer here matches {SERVER_BASE}; pass --image-server" in err
        assert not Manifest.objects.using(TARGET).filter(pid="vol1").exists()

        out, _err = run("vol1", image_server=str(self.target_image_server.pk))
        assert "Imported vol1" in out
        assert set(
            Canvas.objects.using(TARGET).values_list("image_server_id", flat=True)
        ) == {self.target_image_server.pk}

    def test_skips_when_the_ocr_owner_has_no_user_here(self):
        self.build_source("vol1")
        self.target_ocr_user.delete(using=TARGET)

        _out, err = run("vol1")

        assert "OCR owner(s) ocr have no user here" in err
        assert not Manifest.objects.using(TARGET).filter(pid="vol1").exists()

    def test_warns_about_unknown_languages_and_collections(self):
        self.build_source("vol1")
        self.target_language.delete(using=TARGET)
        self.target_collection.delete(using=TARGET)

        out, err = run("vol1")

        assert "Imported vol1" in out
        assert "vol1: unknown language xx" in err
        assert "vol1: no collection here with pid col1 ('Test Collection')" in err

    def test_a_failed_copy_leaves_nothing_behind(self):
        manifest = self.build_source("vol1")
        # A row here with the same id as one of the source's OCR annotations.
        clash = Annotation.objects.filter(canvas__manifest=manifest).last()
        other = target_manifest()
        canvas = Canvas(pid="other-1", manifest=other, position=1)
        Canvas.objects.using(TARGET).bulk_create([canvas])
        Annotation.objects.using(TARGET).bulk_create([Annotation(pk=clash.pk, canvas=canvas)])

        _out, err = run("vol1", "vol2")

        assert "Skipping vol1:" in err
        assert "duplicate key" in err
        assert not Manifest.objects.using(TARGET).filter(pid="vol1").exists()
        assert not Canvas.objects.using(TARGET).filter(pid__startswith="vol1").exists()
        # Later pids still run.
        assert "Skipping vol2: not found in the source database" in err

    def test_refuses_to_copy_a_database_onto_itself(self):
        with self.assertRaisesMessage(CommandError, "same database"):
            call_command("import_manifest", "vol1", source_db="default", stdout=StringIO())
