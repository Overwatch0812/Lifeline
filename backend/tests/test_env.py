"""backend/.env loading."""
import os

import env


def test_reads_values_comments_and_quotes(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text('# comment\n\nLL_A=plain\nLL_B="quoted value"\nLL_C = spaced \nnot a setting\n', encoding="utf-8")
    for k in ("LL_A", "LL_B", "LL_C"):
        monkeypatch.delenv(k, raising=False)
    env.load(f)
    assert (os.environ["LL_A"], os.environ["LL_B"], os.environ["LL_C"]) == ("plain", "quoted value", "spaced")
    for k in ("LL_A", "LL_B", "LL_C"):
        monkeypatch.delenv(k)


def test_shell_variable_wins_over_file(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("LL_D=from-file\n", encoding="utf-8")
    monkeypatch.setenv("LL_D", "from-shell")
    env.load(f)
    assert os.environ["LL_D"] == "from-shell"


def test_missing_file_is_fine(tmp_path):
    env.load(tmp_path / "nope.env")
