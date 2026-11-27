"""Assay adapters. Importing this package registers every built-in adapter."""
from . import base, mpra, ribo, workflow  # noqa: F401  (each adapter module registers itself)
