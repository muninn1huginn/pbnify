"""Field-level encryption for secrets (API keys) stored in the database."""

import base64
import hashlib
import json

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.db import models


def _keys() -> list[str]:
    """FIELD_ENCRYPTION_KEY is "new[,old...]": the first key encrypts, every one of them decrypts."""
    keys = [k.strip() for k in str(settings.FIELD_ENCRYPTION_KEY or "").split(",") if k.strip()]
    if not keys:
        if not settings.DEBUG:
            raise ImproperlyConfigured("FIELD_ENCRYPTION_KEY must be set outside DEBUG mode")
        # Dev-only deterministic key derived from SECRET_KEY.
        keys = [base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest()).decode()]
    return keys


def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(k.encode()) for k in _keys()])


def encrypted_fields():
    """(model, field name) of every encrypted field in the project."""
    from django.apps import apps

    for model in apps.get_models():
        for field in model._meta.concrete_fields:
            if isinstance(field, EncryptedJSONField):
                yield model, field.attname


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken as exc:
        raise ImproperlyConfigured("Cannot decrypt secret: wrong FIELD_ENCRYPTION_KEY?") from exc


class EncryptedJSONField(models.TextField):
    """Stores a dict of credentials encrypted at rest; Python side is a plain dict."""

    def from_db_value(self, value, expression, connection):
        if not value:
            return {}
        return json.loads(decrypt(value))

    def to_python(self, value):
        if isinstance(value, dict) or value is None:
            return value or {}
        if isinstance(value, str) and value.strip().startswith("{"):
            return json.loads(value)
        return json.loads(decrypt(value)) if value else {}

    def get_prep_value(self, value):
        if not value:
            return ""
        return encrypt(json.dumps(value, sort_keys=True))

    def value_to_string(self, obj):
        return json.dumps(self.value_from_object(obj))
