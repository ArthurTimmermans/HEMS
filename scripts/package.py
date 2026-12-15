"""Bundle only runtime files, with paths relative to Home Assistant's config."""

import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components/hems"


def main() -> None:
    version = json.loads((COMPONENT / "manifest.json").read_text())["version"]
    target = ROOT / "dist" / f"HEMS-{version}.zip"
    target.parent.mkdir(exist_ok=True)
    files = {
        file.relative_to(ROOT).as_posix(): file
        for file in COMPONENT.rglob("*")
        if file.suffix in {".json", ".py"}
    }
    files["www/hems-plan-card.js"] = ROOT / "dashboard/hems-plan-card.js"
    with ZipFile(target, "w") as archive:
        for name, file in sorted(files.items()):
            info = ZipInfo(name)
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            archive.writestr(info, file.read_bytes(), compress_type=ZIP_DEFLATED)
    with ZipFile(target) as archive:
        if archive.testzip() is not None:
            raise ValueError("Invalid installation archive")
    print(target)


if __name__ == "__main__":
    main()
