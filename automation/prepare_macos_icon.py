"""Compile size-specific Mac app artwork into ICNS and an Apple asset catalog.

Release builds stage the committed catalog; they do not regenerate artwork.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile


ICON_DIR = Path(__file__).resolve().parents[1] / "packaging/icons/macos"


def icon_checksums(icon_dir: Path) -> dict[str, str]:
    paths = [icon_dir / name for name in (
        "Assets.car", "eidora_icon.icns", "eidora_icon-16.png",
        "eidora_icon-small.svg", "eidora_icon.svg",
    )]
    return {
        path.relative_to(icon_dir).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in paths if path.is_file()
    }


def validate_macos_icon(icon_dir: Path) -> None:
    receipt = json.loads((icon_dir / "catalog.json").read_text(encoding="utf-8"))
    if icon_checksums(icon_dir) != receipt["sha256"]:
        raise RuntimeError("macOS icon sources/catalog changed; run automation/prepare_macos_icon.py and review the icon.")


def prepare(icon_dir: Path = ICON_DIR) -> None:
    if __package__:
        from .prepare_macos_icns import prepare as prepare_icns, render
    else:
        from prepare_macos_icns import prepare as prepare_icns, render

    prepare_icns(icon_dir)
    with tempfile.TemporaryDirectory(prefix="eidora-icon-") as directory:
        output = Path(directory)
        appicon = output / "EIDORA.xcassets/EIDORA.appiconset"
        appicon.mkdir(parents=True)
        images = []
        for logical in (16, 32, 128, 256, 512):
            for density in (1, 2):
                suffix = "@2x" if density == 2 else ""
                filename = f"icon_{logical}x{logical}{suffix}.png"
                render(logical * density, appicon / filename, icon_dir)
                images.append({"idiom": "mac", "size": f"{logical}x{logical}",
                               "scale": f"{density}x", "filename": filename})
        (appicon / "Contents.json").write_text(json.dumps({
            "images": images, "info": {"version": 1, "author": "xcode"},
        }))
        subprocess.run(
            [
                "xcrun", "actool", str(appicon.parent),
                "--compile", str(output), "--platform", "macosx",
                "--target-device", "mac", "--minimum-deployment-target", "12.0",
                "--app-icon", "EIDORA", "--include-all-app-icons",
                "--output-partial-info-plist", str(output / "icon-info.plist"),
                "--output-format", "human-readable-text",
            ],
            check=True,
        )
        catalog = output / "Assets.car"
        entries = json.loads(subprocess.check_output(["xcrun", "assetutil", "--info", str(catalog)]))
        sizes = {(entry.get("PixelWidth"), entry.get("Scale")) for entry in entries
                 if entry.get("AssetType") == "Icon Image" and entry.get("Name") == "EIDORA"}
        expected = {(logical * density, density)
                    for logical in (16, 32, 128, 256, 512) for density in (1, 2)}
        if sizes != expected:
            raise RuntimeError("Apple's compiler did not preserve the size-specific EIDORA icons.")
        # Modern macOS uses the catalog to avoid gray plates on legacy small
        # ICNS entries. Keep the complete ICNS family for fallback and Qt exports.
        shutil.copy2(catalog, icon_dir / "Assets.car")
    xcode = subprocess.check_output(["xcodebuild", "-version"], text=True).strip()
    receipt = {"compiler": xcode, "sha256": icon_checksums(icon_dir)}
    (icon_dir / "catalog.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    prepare()
