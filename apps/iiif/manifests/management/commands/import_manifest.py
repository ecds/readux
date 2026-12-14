"""Copy manifests from another Readux database by pid.

Reads each manifest's rows straight from the source database (e.g. staging)
and writes them here unchanged: the Manifest with its notes and related
links, its Canvases and their OCR annotations. User annotations are never
copied. Images and OCR files are assumed to already be where both instances
can reach them, so only database rows are copied.

Rows keep their ids, timestamps and every other column. The only values
rewritten are references to rows that exist separately in each database:
image servers, users, languages, collections and content types.
"""

from os import environ
from tempfile import SpooledTemporaryFile

import environ as django_environ
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import DEFAULT_DB_ALIAS, DatabaseError, connections, transaction
from apps.iiif.annotations.models import Annotation
from apps.iiif.canvases.models import Canvas
from apps.iiif.kollections.models import Collection
from apps.iiif.manifests.models import (
    ImageServer,
    Language,
    Manifest,
    Note,
    RelatedLink,
    ValueByLanguage,
)
from apps.iiif.manifests.tasks import index_manifest_task
from apps.users.models import User

SOURCE_ALIAS = "import_manifest_source"
# COPY buffers in memory up to this size, then spills to a temp file.
COPY_BUFFER_BYTES = 64 * 1024 * 1024
SERIAL_FIELDS = ("AutoField", "BigAutoField", "SmallAutoField")

COPIED_MODELS = (
    Manifest,
    Manifest.languages.through,
    Manifest.collections.through,
    Note,
    RelatedLink,
    ValueByLanguage,
    Canvas,
    Annotation,
    ImageServer,
    Language,
    Collection,
    User,
)


class ManifestNotImported(Exception):
    """A pid that can't be imported; reported and skipped, not fatal."""


class Command(BaseCommand):
    help = (
        "Copy manifests, their canvases and OCR (no user annotations) from "
        "another Readux database, e.g. staging."
    )

    def add_arguments(self, parser):
        parser.add_argument("pids", nargs="+", help="Manifest pid(s) to copy.")
        parser.add_argument(
            "--source-db",
            default=environ.get("SOURCE_DATABASE_URL"),
            help="Database URL of the Readux instance to copy from, or the "
            "name of a database in DATABASES. Defaults to $SOURCE_DATABASE_URL.",
        )
        parser.add_argument(
            "--database",
            default=DEFAULT_DB_ALIAS,
            help="Database to copy into. Defaults to the default database.",
        )
        parser.add_argument(
            "--image-server",
            help="ImageServer id to attach. Matched from the source's image "
            "server when omitted.",
        )

    def handle(self, *args, **options):
        if not options["source_db"]:
            raise CommandError("Pass --source-db or set SOURCE_DATABASE_URL.")
        source = connections[source_alias(options["source_db"])]
        target = connections[options["database"]]
        if same_database(source, target):
            raise CommandError("The source and target are the same database.")
        check_schemas(source, target)

        image_server = None
        if options["image_server"]:
            try:
                image_server = ImageServer.objects.using(target.alias).get(
                    pk=options["image_server"]
                )
            except (ImageServer.DoesNotExist, ValidationError) as error:
                raise CommandError(
                    f"ImageServer {options['image_server']} not found."
                ) from error

        for pid in options["pids"]:
            if Manifest.objects.using(target.alias).filter(pid=pid).exists():
                self.stderr.write(
                    self.style.WARNING(
                        f"Skipping {pid}: a manifest with this pid already exists."
                    )
                )
                continue
            try:
                counts = self.copy_manifest(source, target, pid, image_server)
            except (ManifestNotImported, DatabaseError) as error:
                self.stderr.write(self.style.WARNING(f"Skipping {pid}: {error}"))
                continue
            self.stdout.write(
                self.style.SUCCESS(
                    f"Imported {pid}: {counts['canvases']} canvases, "
                    f"{counts['annotations']} OCR annotations."
                )
            )

    def copy_manifest(self, source, target, pid, image_server=None):
        rows = fetch(
            source,
            f"SELECT id FROM {table(Manifest)} WHERE pid = %s",
            [pid],
        )
        if not rows:
            raise ManifestNotImported("not found in the source database")
        if len(rows) > 1:
            raise ManifestNotImported("several manifests in the source share this pid")
        manifest_id = rows[0][0]

        canvas_pids = [
            row[0]
            for row in fetch(
                source,
                f"SELECT pid FROM {table(Canvas)} WHERE manifest_id = %s",
                [manifest_id],
            )
        ]
        existing = list(
            Canvas.objects.using(target.alias)
            .filter(pid__in=canvas_pids)
            .values_list("pid", flat=True)[:5]
        )
        if existing:
            # Readux looks canvases up by pid alone, so a collision would
            # serve one volume's pages or OCR for the other.
            raise ManifestNotImported(
                f"canvas pid(s) already exist here: {', '.join(existing)}"
            )

        image_servers = self.map_image_servers(
            source, target, manifest_id, image_server
        )
        owners = self.map_owners(source, target, manifest_id)
        canvases = f"SELECT id FROM {table(Canvas)} WHERE manifest_id = %s"
        related_links = f"SELECT id FROM {table(RelatedLink)} WHERE manifest_id = %s"

        with transaction.atomic(using=target.alias):
            copy_rows(
                source,
                target,
                Manifest,
                "id = %s",
                [manifest_id],
                replace={"image_server_id": image_servers},
            )
            copy_rows(source, target, Note, "manifest_id = %s", [manifest_id])
            copy_rows(source, target, RelatedLink, "manifest_id = %s", [manifest_id])
            copy_rows(
                source,
                target,
                ValueByLanguage,
                f"content_type_id = %s AND object_id IN ({related_links})",
                [content_type_id(source, RelatedLink), manifest_id],
                replace={
                    "content_type_id": {
                        content_type_id(source, RelatedLink): content_type_id(
                            target, RelatedLink
                        )
                    }
                },
            )
            canvas_count = copy_rows(
                source,
                target,
                Canvas,
                "manifest_id = %s",
                [manifest_id],
                replace={"image_server_id": image_servers},
            )
            annotation_count = copy_rows(
                source,
                target,
                Annotation,
                f"canvas_id IN ({canvases})",
                [manifest_id],
                replace={"owner_id": owners},
            )
            self.copy_languages(source, target, pid, manifest_id)
            self.copy_collections(source, target, pid, manifest_id)

            if target.alias == DEFAULT_DB_ALIAS:
                # The index task reads the default database, so it can only
                # run once the copy is committed there.
                transaction.on_commit(
                    lambda: index_manifest_task.delay(str(manifest_id)),
                    using=target.alias,
                )

        return {"canvases": canvas_count, "annotations": annotation_count}

    def map_image_servers(self, source, target, manifest_id, image_server):
        """Map each image server the source rows use to one here: the one
        passed in, else a row with the same id or the same server_base."""
        source_servers = fetch(
            source,
            f"SELECT id, server_base FROM {table(ImageServer)} WHERE id IN ("
            f"SELECT image_server_id FROM {table(Manifest)} WHERE id = %s "
            f"UNION SELECT image_server_id FROM {table(Canvas)} WHERE manifest_id = %s)",
            [manifest_id, manifest_id],
        )
        if image_server is not None:
            return {server_id: image_server.pk for server_id, _base in source_servers}

        local = list(ImageServer.objects.using(target.alias).all())
        mapping = {}
        for server_id, server_base in source_servers:
            same_id = [server for server in local if str(server.pk) == str(server_id)]
            matches = same_id or [
                server
                for server in local
                if server.server_base.rstrip("/") == server_base.rstrip("/")
            ]
            if not matches:
                raise ManifestNotImported(
                    f"no ImageServer here matches {server_base}; pass --image-server"
                )
            if len(matches) > 1:
                ids = ", ".join(str(server.pk) for server in matches)
                raise ManifestNotImported(
                    f"several ImageServers match {server_base} ({ids}); "
                    "pass --image-server"
                )
            mapping[server_id] = matches[0].pk
        return mapping

    def map_owners(self, source, target, manifest_id):
        """Map the users who own the OCR (normally just "ocr") by username."""
        source_owners = fetch(
            source,
            f"SELECT id, username FROM {table(User)} WHERE id IN ("
            f"SELECT DISTINCT owner_id FROM {table(Annotation)} WHERE canvas_id IN ("
            f"SELECT id FROM {table(Canvas)} WHERE manifest_id = %s))",
            [manifest_id],
        )
        local = dict(
            User.objects.using(target.alias)
            .filter(username__in=[username for _id, username in source_owners])
            .values_list("username", "pk")
        )
        missing = [username for _id, username in source_owners if username not in local]
        if missing:
            raise ManifestNotImported(
                f"OCR owner(s) {', '.join(missing)} have no user here"
            )
        return {user_id: local[username] for user_id, username in source_owners}

    def copy_languages(self, source, target, pid, manifest_id):
        through = Manifest.languages.through
        codes = [
            row[0]
            for row in fetch(
                source,
                f"SELECT language.code FROM {table(through)} link "
                f"JOIN {table(Language)} language ON language.id = link.language_id "
                "WHERE link.manifest_id = %s",
                [manifest_id],
            )
        ]
        local = dict(
            Language.objects.using(target.alias)
            .filter(code__in=codes)
            .values_list("code", "pk")
        )
        for code in codes:
            if code not in local:
                self.stderr.write(self.style.WARNING(f"{pid}: unknown language {code}"))
        # bulk_create skips m2m_changed, which would queue a search index
        # update before this transaction commits.
        through.objects.using(target.alias).bulk_create(
            [through(manifest_id=manifest_id, language_id=local[c]) for c in codes if c in local]
        )

    def copy_collections(self, source, target, pid, manifest_id):
        through = Manifest.collections.through
        collections = fetch(
            source,
            f"SELECT collection.pid, collection.label FROM {table(through)} link "
            f"JOIN {table(Collection)} collection ON collection.id = link.collection_id "
            "WHERE link.manifest_id = %s",
            [manifest_id],
        )
        local = dict(
            Collection.objects.using(target.alias)
            .filter(pid__in=[collection_pid for collection_pid, _label in collections])
            .values_list("pid", "pk")
        )
        for collection_pid, label in collections:
            if collection_pid not in local:
                self.stderr.write(
                    self.style.WARNING(
                        f"{pid}: no collection here with pid {collection_pid} ('{label}')"
                    )
                )
        through.objects.using(target.alias).bulk_create(
            [
                through(manifest_id=manifest_id, collection_id=local[collection_pid])
                for collection_pid, _label in collections
                if collection_pid in local
            ]
        )


def source_alias(source_db):
    """Use a database already in DATABASES, or register one from a URL."""
    if source_db in connections.settings:
        return source_db
    if "://" not in source_db:
        raise CommandError(f"{source_db} is neither a database URL nor in DATABASES.")
    config = django_environ.Env.db_url_config(source_db)
    connections.settings[SOURCE_ALIAS] = connections.configure_settings(
        {DEFAULT_DB_ALIAS: {}, SOURCE_ALIAS: config}
    )[SOURCE_ALIAS]
    return SOURCE_ALIAS


def same_database(source, target):
    keys = ("HOST", "PORT", "NAME")
    return all(source.settings_dict[k] == target.settings_dict[k] for k in keys)


def check_schemas(source, target):
    """Rows are copied column for column, so both databases must be on the
    same migrations for every table involved."""
    for model in COPIED_MODELS:
        source_columns = set(columns(source, model))
        target_columns = set(columns(target, model))
        if source_columns != target_columns:
            differences = ", ".join(sorted(source_columns ^ target_columns))
            raise CommandError(
                f"{table(model)} differs between the databases ({differences}). "
                "Run the same migrations on both first."
            )


def copy_rows(source, target, model, where, params, replace=None):
    """Copy the model's rows matching `where` with Postgres COPY, column for
    column. `replace` maps a column to {source value: target value}."""
    replace = replace or {}
    names = columns(target, model)
    if model._meta.pk.get_internal_type() in SERIAL_FIELDS:
        # Serial ids would collide with rows already here; let the target
        # assign them. Nothing copied references these rows by id.
        names = [name for name in names if name != model._meta.pk.column]

    with source.cursor() as source_cursor:
        selected = ", ".join(
            mapped(source_cursor, name, replace[name]) if name in replace else quote(name)
            for name in names
        )
        query = source_cursor.mogrify(
            f"SELECT {selected} FROM {table(model)} WHERE {where}", params
        ).decode()
        # copy_expert is psycopg2's own method, so its errors need wrapping
        # to arrive as Django's DatabaseError subclasses.
        with SpooledTemporaryFile(max_size=COPY_BUFFER_BYTES) as buffer:
            with source.wrap_database_errors:
                source_cursor.copy_expert(f"COPY ({query}) TO STDOUT", buffer)
            buffer.seek(0)
            with target.cursor() as target_cursor, target.wrap_database_errors:
                target_cursor.copy_expert(
                    f"COPY {table(model)} ({', '.join(quote(n) for n in names)}) "
                    "FROM STDIN",
                    buffer,
                )
                return target_cursor.rowcount


def mapped(cursor, name, mapping):
    """A SQL expression that swaps each source value for its target value."""
    if not mapping:
        return "NULL"
    whens = " ".join(
        cursor.mogrify("WHEN %s THEN %s", [str(old), str(new)]).decode()
        for old, new in mapping.items()
    )
    return f"CASE {quote(name)} {whens} END"


def content_type_id(connection, model):
    rows = fetch(
        connection,
        "SELECT id FROM django_content_type WHERE app_label = %s AND model = %s",
        [model._meta.app_label, model._meta.model_name],
    )
    return rows[0][0] if rows else None


def columns(connection, model):
    with connection.cursor() as cursor:
        return [
            column.name
            for column in connection.introspection.get_table_description(
                cursor, model._meta.db_table
            )
        ]


def fetch(connection, sql, params):
    with connection.cursor() as cursor:
        cursor.execute(sql, params)
        return cursor.fetchall()


def table(model):
    return quote(model._meta.db_table)


def quote(name):
    return connections[DEFAULT_DB_ALIAS].ops.quote_name(name)
