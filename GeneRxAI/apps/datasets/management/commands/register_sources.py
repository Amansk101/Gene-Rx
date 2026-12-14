"""``register_sources`` — upsert the dataset source catalogue from the registry."""
from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.datasets import sources


class Command(BaseCommand):
    help = "Register/refresh the biomedical dataset sources declared in apps.datasets.sources."

    def handle(self, *args, **options):
        created, updated = sources.register_sources()
        self.stdout.write(
            self.style.SUCCESS(
                f"Dataset sources registered: {created} created, {updated} updated "
                f"({len(sources.SOURCE_REGISTRY)} total)."
            )
        )
