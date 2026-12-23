import re
import sys
import zipfile
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from api import files, plugins
from osticket.models import Attachment, File, FileChunk, ThreadEntry, Ticket

from . import _cli

UNITS = {"": 1, "k": 1 << 10, "m": 1 << 20, "g": 1 << 30}
CRITERIA = ("ticket", "file_id", "name", "backend", "status", "min_size", "max_size")


def size(value: str) -> int:
    if not (found := re.fullmatch(r"([\d.]+)\s*([kmg]?)i?b?", value.strip(), re.I)):
        raise ValueError(value)
    return int(float(found[1]) * UNITS[found[2].lower()])


def _attached_to(tickets):
    entries = ThreadEntry.objects.filter(thread__object_type="T", thread__object_id__in=tickets.values("pk"))
    return Attachment.objects.filter(type=files.ENTRY, object_id__in=entries.values("pk")).values("file_id")


def matching(options):
    found = File.objects.order_by("pk")
    if options["ticket"]:
        found = found.filter(pk__in=_attached_to(Ticket.objects.filter(pk=options["ticket"])))
    if options["status"]:
        found = found.filter(pk__in=_attached_to(Ticket.objects.filter(status__state=options["status"])))
    for key, lookup in (("file_id", "pk"), ("name", "name__icontains"), ("backend", "bk"), ("min_size", "size__gte"),
                        ("max_size", "size__lte")):
        if options[key] not in (None, ""):
            found = found.filter(**{lookup: options[key]})
    return found[: options["limit"]] if options["limit"] else found


def one(options) -> File:
    found = list(matching(options | {"limit": 2}))
    if len(found) != 1:
        raise CommandError("no file matches" if not found else "select exactly one file (--file-id)")
    return found[0]


def move(file: File, target: str) -> None:
    """Write to the new storage and read it back before the old copy goes."""
    data = files.content(file)
    old = File(pk=file.pk, key=file.key, bk=file.bk, attrs=file.attrs)
    attrs = None
    if target == "D":
        FileChunk.objects.filter(file=file).delete()
        for index in range(0, len(data), files.CHUNK_SIZE):
            FileChunk.objects.create(file=file, chunk_id=index // files.CHUNK_SIZE, filedata=data[index:index + files.CHUNK_SIZE])
    else:
        store, values = plugins.storage_for(target)
        attrs = store.write(file.key, data, values) or None
    if files.content(File(pk=file.pk, key=file.key, bk=target, attrs=attrs)) != data:
        raise CommandError("what was written does not read back the same")
    File.objects.filter(pk=file.pk).update(bk=target, attrs=attrs)
    if not files.delete_content(old):
        raise CommandError("moved, but the old copy could not be deleted")


class Command(BaseCommand):
    help = "List, save, replace, move and delete stored files (attachments, logos)."

    def add_arguments(self, parser):
        parser.add_argument("action", choices=("list", "backends", "dump", "load", "zip", "migrate", "expunge"))
        parser.add_argument("-T", "--ticket", type=int, help="ticket id")
        parser.add_argument("-F", "--file-id", type=int)
        parser.add_argument("-N", "--name", help="part of the file name")
        parser.add_argument("-b", "--backend", help="storage the files are in (see backends)")
        parser.add_argument("-S", "--status", choices=("open", "closed", "archived", "deleted"), help="ticket state")
        parser.add_argument("-z", "--min-size", type=size, help="bytes, or with k, M, G")
        parser.add_argument("-Z", "--max-size", type=size)
        parser.add_argument("--limit", type=int)
        parser.add_argument("-m", "--to", help="migrate: the storage to move to")
        parser.add_argument("-f", "--file", help="zip: the archive to write; load: the file to read (default: standard input)")
        parser.add_argument("--yes", action="store_true", help="expunge without asking")

    def handle(self, *args, action, **options):
        getattr(self, action)(options)

    def backends(self, options):
        self.stdout.write("D  the database")
        for plugin_id, row in plugins.registry().items():
            for handler in row["handlers"]:
                if handler.startswith("storage:"):
                    self.stdout.write(f"{handler.partition(':')[2]}  plugin {plugin_id}")

    def list(self, options):
        for f in matching(options):
            self.stdout.write(f"{f.pk:6d} {f.bk} {f.size:10d} {f.created:%Y-%m-%d %H:%M} {f.type}  {f.name}")

    def dump(self, options):
        data = files.content(one(options))
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()

    def load(self, options):
        file = one(options)
        path = options["file"]
        data = Path(path).read_bytes() if path and path != "-" else sys.stdin.buffer.read()
        if not data:
            raise CommandError("there is nothing to load")
        with transaction.atomic():
            if not files.delete_content(file):
                raise CommandError("its storage is not available")
            file.bk, file.attrs, file.size = "D", None, len(data)
            file.signature = files.key_and_signature(data)[1]
            file.save()
            files.save_content(file, data)
        self.stdout.write(f"Replaced the content of file {file.pk}.")

    def zip(self, options):
        if not options["file"]:
            raise CommandError("name the archive with -f")
        count = 0
        with zipfile.ZipFile(options["file"], "w", zipfile.ZIP_DEFLATED) as archive:
            for f in matching(options):
                name = Path((f.name or "file").replace("\\", "/")).name
                with _cli.plain_errors():
                    archive.writestr(f"{Path(name).stem}-{f.pk}{Path(name).suffix}", files.content(f))
                count += 1
        self.stdout.write(f"Saved {count} files to {options['file']}.")

    def migrate(self, options):
        target = options["to"]
        if not target or (target != "D" and plugins.storage_for(target) is None):
            raise CommandError("--to must be D or an enabled storage plugin (see backends)")
        moved = failed = 0
        for f in matching(options):
            if f.bk == target:
                continue
            try:
                move(f, target)
                moved += 1
            except Exception as exc:  # noqa: BLE001 - report the file and carry on with the rest
                failed += 1
                self.stderr.write(f"{f.pk} {f.name}: {getattr(exc, 'detail', exc)}")
        self.stdout.write(f"Moved {moved} files, {failed} failed.")

    def expunge(self, options):
        if all(options[c] in (None, "") for c in CRITERIA):
            raise CommandError("say which files (--file-id, --ticket, --name, ...)")
        found = list(matching(options))
        if not options["yes"] and input(f"Delete {len(found)} files for good? Type yes: ") != "yes":
            raise CommandError("nothing was deleted")
        count = 0
        for f in found:
            if not files.delete_content(f):
                self.stderr.write(f"{f.pk} {f.name}: its storage is not available, left alone")
                continue
            Attachment.objects.filter(file=f).delete()
            f.delete()
            count += 1
        self.stdout.write(f"Deleted {count} files.")
