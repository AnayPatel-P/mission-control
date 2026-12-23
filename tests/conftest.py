import pytest


@pytest.fixture(autouse=True)
def _no_real_browser(monkeypatch):
    # cli.build_config wires the real `open -g` on macOS; tests must never open a browser.
    monkeypatch.setenv("MC_AUTO_OPEN", "off")


@pytest.fixture(autouse=True)
def _no_real_claude(monkeypatch):
    # The default "auto" narrator falls back to the real claude CLI when Ollama is down; tests stay offline.
    monkeypatch.setenv("MC_NARRATOR", "ollama")


@pytest.fixture(autouse=True)
def _no_real_vault(monkeypatch, tmp_path):
    # Never see or write the real second-brain vault: point home at an empty dir (tests set MC_VAULT to opt in).
    from pathlib import Path
    monkeypatch.delenv("MC_VAULT", raising=False)
    fake_home = tmp_path / "fake-home"
    fake_home.mkdir()
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: fake_home))
