"""Verify that every installation path uses the same bundled dashboard card."""

from zipfile import ZipFile

from scripts import package, preview


def test_bundled_card(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "DIST", tmp_path)
    monkeypatch.setattr(preview, "OUT", tmp_path / "preview.html")
    package.main()
    preview.main()

    card = "custom_components/hems/frontend/hems-plan-card.js"
    source = (package.ROOT / card).read_bytes()
    with ZipFile(next(tmp_path.glob("HEMS-*.zip"))) as archive:
        assert archive.read(card) == source
        assert all(
            name.startswith("custom_components/hems/") for name in archive.namelist()
        )
    assert source in preview.OUT.read_bytes()
    assert "<hems-managed-plan-card>" in preview.OUT.read_text()
