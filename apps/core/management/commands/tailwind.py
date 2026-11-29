"""Build the Tailwind CSS + daisyUI stylesheet with the standalone Tailwind CLI (no Node needed).

    uv run python manage.py tailwind            # one-off minified build
    uv run python manage.py tailwind --watch    # rebuild on template/JS changes while developing
    uv run python manage.py tailwind --check    # fail if static/css/app.css is out of date (CI)

The CLI binary is fetched once by `pytailwindcss` (a dev dependency) and cached in the virtualenv.
daisyUI is vendored as static/src/vendor/daisyui*.mjs, so the build works offline after the first run.
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

TAILWIND_VERSION = "v4.1.17"
SOURCE = Path(settings.BASE_DIR) / "static" / "src" / "app.css"
OUTPUT = Path(settings.BASE_DIR) / "static" / "css" / "app.css"


class Command(BaseCommand):
    help = "Build static/css/app.css from static/src/app.css with Tailwind CSS and daisyUI."

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument("--watch", action="store_true", help="Rebuild whenever a source file changes.")
        mode.add_argument("--check", action="store_true", help="Exit non-zero if the built CSS is stale.")

    def handle(self, *args, watch=False, check=False, **options):
        try:
            import pytailwindcss
        except ImportError as exc:  # pragma: no cover - dev dependency missing
            raise CommandError("pytailwindcss is not installed. Run `uv sync` (it is a dev dependency).") from exc

        version = os.environ.get("TAILWINDCSS_VERSION", TAILWIND_VERSION)
        bin_path = pytailwindcss.get_bin_path(version)
        if not bin_path.exists():
            self.stdout.write(f"Downloading the Tailwind CSS {version} CLI (once)…")
            pytailwindcss.install(version, bin_path)
        binary = str(bin_path)

        if check:
            with tempfile.TemporaryDirectory() as tmp:
                fresh = Path(tmp) / "app.css"
                self._run([binary, "-i", str(SOURCE), "-o", str(fresh), "--minify"])
                if not OUTPUT.exists() or fresh.read_bytes() != OUTPUT.read_bytes():
                    raise CommandError("static/css/app.css is out of date. Run `uv run python manage.py tailwind`.")
            self.stdout.write(self.style.SUCCESS("static/css/app.css is up to date."))
            return

        cmd = [binary, "-i", str(SOURCE), "-o", str(OUTPUT)]
        cmd.append("--watch" if watch else "--minify")
        self._run(cmd)
        if not watch:
            self.stdout.write(self.style.SUCCESS(f"Built {OUTPUT.relative_to(settings.BASE_DIR)}"))

    def _run(self, cmd):
        try:
            subprocess.run(cmd, check=True, cwd=settings.BASE_DIR)
        except subprocess.CalledProcessError as exc:
            raise CommandError(f"Tailwind CLI failed with exit code {exc.returncode}.") from exc
        except KeyboardInterrupt:  # --watch
            sys.exit(0)
