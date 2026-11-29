from django.apps import AppConfig


class TunisovereignCoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "backend.tunisovereign_core"
    label = "tunisovereign_core"

    def ready(self):
        from . import n8n_bridge  # noqa: F401  (registers the n8n webhook signals)
