"""Data providers that feed the continuous harvest pipeline.

Importing the provider modules here is what registers them — the ``@register``
decorator only runs when the module is imported.
"""
from app.services.providers.base import (
    BaseProvider,
    PROVIDERS,
    get_provider,
    normalize_record,
    register,
)
from app.services.providers import fmcsa, census_csv, simulated  # noqa: F401  (registers providers)

__all__ = [
    "BaseProvider",
    "PROVIDERS",
    "get_provider",
    "normalize_record",
    "register",
]
