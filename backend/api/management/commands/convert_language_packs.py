from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from api.i18n.packs import convert


class Command(BaseCommand):
    help = "Turns osTicket language packs (.phar) into .po files and message texts, e.g. those of a site that moves over."

    def add_arguments(self, parser):
        parser.add_argument("source", help="a .phar file, or a folder of them")
        parser.add_argument("--out", default=str(settings.BASE_DIR / "locale"))

    def handle(self, *args, source, out, **options):
        path = Path(source)
        packs = sorted(path.glob("*.phar")) if path.is_dir() else [path]
        if not packs or not all(p.is_file() for p in packs):
            raise CommandError(f"No language pack at {source}")
        for pack in packs:
            if path.is_dir() and not pack.stat().st_size:
                self.stderr.write(f"{pack.stem}: empty file, skipped")
                continue
            try:
                self.stdout.write(f"{pack.stem}: {convert(pack, Path(out))} texts")
            except ValueError as error:
                raise CommandError(str(error)) from None
