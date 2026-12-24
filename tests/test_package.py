"""Verify that the offline previews and install archive use the runtime cards."""

from base64 import b64encode
from zipfile import ZipFile

from scripts import package, preview


def test_bundled_cards(tmp_path, monkeypatch):
    monkeypatch.setattr(package, "DIST", tmp_path)
    monkeypatch.setattr(preview, "OUT", tmp_path / "preview.html")
    package.main()
    preview.main()

    plan = "hems-plan-card.js"
    compare = "hems-comparison-card.mjs"
    savings = "hems-savings-card.mjs"
    dependencies = ("comparison.mjs", "comparison-history.mjs")
    nested = {
        "savings.mjs": "savings-dispatch.mjs",
        "savings-history.mjs": "comparison-history.mjs",
    }
    with ZipFile(next(tmp_path.glob("HEMS-*.zip"))) as archive:
        for name in (
            plan,
            "charging-windows.mjs",
            compare,
            *dependencies,
            savings,
            *nested,
            *nested.values(),
        ):
            path = f"custom_components/hems/frontend/{name}"
            assert archive.read(path) == (package.ROOT / path).read_bytes()
        assert all(
            name.startswith("custom_components/hems/") for name in archive.namelist()
        )

    plan_html = preview.OUT.read_bytes()
    windows = b"data:text/javascript;base64," + b64encode(
        (preview.FRONTEND / "charging-windows.mjs").read_bytes()
    )
    assert windows in plan_html
    assert (preview.FRONTEND / plan).read_bytes() in plan_html.replace(
        windows, b"./charging-windows.mjs"
    )
    assert b'"vehicles": [' in plan_html
    assert b"<hems-managed-plan-card>" in plan_html
    assert b"demoHistory" not in plan_html

    compare_html = (tmp_path / "hems-compare.html").read_bytes()
    assert b"<hems-comparison-card>" in compare_html
    assert b"demoHistory" in compare_html
    assert b'"demo": true' in compare_html
    assert b'"spot":' in compare_html
    for name in dependencies:
        original = f"./{name}".encode()
        embedded = b"data:text/javascript;base64," + b64encode(
            (preview.FRONTEND / name).read_bytes()
        )
        assert original not in compare_html
        assert embedded in compare_html
        compare_html = compare_html.replace(embedded, original)
    assert (preview.FRONTEND / compare).read_bytes() in compare_html

    savings_html = (tmp_path / "hems-savings.html").read_bytes()
    assert b"<hems-savings-card>" in savings_html
    assert b"demoSavings" in savings_html
    assert b'"demo": true' in savings_html
    assert b'"ev_power": "sensor.charger"' in savings_html
    # A relative import inside a data URL cannot resolve on a file:// page.
    # Verify both levels against the exact runtime modules.
    for module, leaf in nested.items():
        leaf_url = b"data:text/javascript;base64," + b64encode(
            (preview.FRONTEND / leaf).read_bytes()
        )
        source = (preview.FRONTEND / module).read_bytes()
        inlined = source.replace(f"./{leaf}".encode(), leaf_url)
        assert leaf_url in inlined
        url = b"data:text/javascript;base64," + b64encode(inlined)
        assert url in savings_html
        savings_html = savings_html.replace(url, f"./{module}".encode())
    assert (preview.FRONTEND / savings).read_bytes() in savings_html
