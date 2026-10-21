"""Re-encrypt every stored secret with the current key, so an old key can be dropped.

1. Put a new key first: FIELD_ENCRYPTION_KEY=<new>,<old>  (restart the app and workers)
2. python manage.py rotate_encryption_key
3. Drop the old key: FIELD_ENCRYPTION_KEY=<new>  (restart again)
"""

from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.crypto import encrypted_fields


class Command(BaseCommand):
    help = "Re-encrypt all stored secrets with the first key in FIELD_ENCRYPTION_KEY"

    def handle(self, *args, **options):
        total = 0
        with transaction.atomic():  # all or nothing: never half the secrets on a key about to be dropped
            for model, column in encrypted_fields():
                n = 0
                # Reading decrypts with whichever key fits; writing encrypts with the first one.
                for pk, value in model._base_manager.values_list("pk", column).iterator():
                    if value:
                        model._base_manager.filter(pk=pk).update(**{column: value})
                        n += 1
                total += n
                self.stdout.write(f"{model._meta.label}.{column}: {n}")
        self.stdout.write(self.style.SUCCESS(f"{total} secrets re-encrypted with the current key"))
