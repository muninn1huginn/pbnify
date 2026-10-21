"""The platform's Claude API account. One per platform, set by an admin; site generation uses it."""

from django.db import models

from apps.core.crypto import EncryptedJSONField
from apps.core.models import TimeStamped

MODELS = [
    ("claude-opus-5-5", "Claude Opus 5.5 (default: best quality for articles)"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5 (cheaper, fast)"),
    ("claude-haiku-5-5", "Claude Haiku 5.5 (cheapest, simple texts)"),
    ("claude-fable-5-1", "Claude Fable 5.1 (most capable, most expensive)"),
]


class ClaudeAccount(TimeStamped):
    credentials = EncryptedJSONField(blank=True, help_text='{"api_key": "sk-ant-..."}; never returned by the API')
    model = models.CharField(max_length=64, choices=MODELS, default="claude-opus-5-5")
    is_active = models.BooleanField(default=True)
    last_check = models.JSONField(default=dict, blank=True)

    @classmethod
    def current(cls) -> "ClaudeAccount":
        return cls.objects.get_or_create(pk=1)[0]

    @property
    def has_key(self) -> bool:
        return bool((self.credentials or {}).get("api_key"))

    def key_hint(self) -> str:
        key = (self.credentials or {}).get("api_key", "")
        return f"{key[:10]}…{key[-4:]}" if len(key) > 16 else ""

    def client(self):
        import anthropic

        if not self.has_key:
            raise ValueError("No Claude API key: an admin adds it in Settings → Claude API")
        return anthropic.Anthropic(api_key=self.credentials["api_key"])
