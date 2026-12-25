from __future__ import annotations

import pytest


@pytest.fixture(autouse=True)
def _no_language_servers_by_default(monkeypatch):
    """Unit tests must not spawn pyright/pylsp/tsserver from the host PATH."""
    monkeypatch.setenv("SIDEKICK_LSP", "0")


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """Point tenant storage and the secret key at a throwaway folder."""
    from metateam.services import secret_store, tenant_context
    from metateam.session import tenant_context as real_tenant_context

    # ``metateam.services.tenant_context`` is a compat shim; its functions keep
    # the real module's globals, so patching only the shim leaves storage at the
    # repository path and leaks state between tests.
    monkeypatch.setattr(tenant_context, "ROOT", tmp_path)
    monkeypatch.setattr(real_tenant_context, "ROOT", tmp_path)
    monkeypatch.setattr(secret_store, "SECRET_PATH", tmp_path / "data" / ".secret_key")
    monkeypatch.setattr(secret_store, "_fernet", None)
    tenant_context.reset_user()
    return tmp_path
