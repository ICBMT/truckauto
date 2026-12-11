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
import importlib

# Imported for their side effect only: each module's ``@register`` call populates
# PROVIDERS. Importing them by name here keeps static analysis honest.
for _module in ("dot_census", "census_csv"):
    importlib.import_module(f"app.services.providers.{_module}")
del _module

__all__ = [
    "BaseProvider",
    "PROVIDERS",
    "get_provider",
    "normalize_record",
    "register",
]
