import sys
import types


def make_module(name: str = "fake", source: str = "") -> types.ModuleType:
    """Crea un módulo de web en memoria a partir de código fuente (para tests)."""
    module = types.ModuleType(f"sites_test.{name}")
    sys.modules[module.__name__] = module
    exec(compile(source, f"<{name}>", "exec"), module.__dict__)
    return module
