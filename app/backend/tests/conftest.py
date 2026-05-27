"""Conftest — adiciona app/backend ao sys.path pra importar clickup_apply."""
import os
import sys

# tests/ vive em app/backend/tests; subir 1 nível pra incluir app/backend no path.
_BACKEND_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
if _BACKEND_DIR not in sys.path:
    sys.path.insert(0, _BACKEND_DIR)
