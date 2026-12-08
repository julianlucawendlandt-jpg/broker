"""The built-in feature specs. Importing this package registers each one as the default of its
built-in adapter."""
from . import mpra, ribo, workflow  # noqa: F401  (each preset module registers itself)
