import base64
import io
import json
import re
import shutil
from pathlib import Path

from PIL import Image, ImageOps


def main():
    root = Path(__file__).resolve().parents[1]
    source = root.parent / "Solace.webp"
    if not source.is_file():
        raise SystemExit(f"Brand image not found: {source}")
    with Image.open(source) as image:
        image = image.convert("RGBA")
        bounds = image.getbbox()
        if not bounds:
            raise SystemExit("Brand image is empty")
        image = image.crop(bounds)
        icon = Image.new("RGBA", (256, 256))
        mark = ImageOps.contain(image, (228, 228), Image.Resampling.LANCZOS)
        icon.alpha_composite(mark, ((256 - mark.width) // 2, (256 - mark.height) // 2))
    if not (root / 'Solace.webp').exists():
        shutil.copyfile(source, root / 'Solace.webp')
    icon.save(root / "solace.ico", sizes=[(size, size) for size in (16, 24, 32, 48, 64, 128, 256)])
    preview = icon.resize((96, 96), Image.Resampling.LANCZOS)
    preview.save(root / "solace-logo.png", optimize=True)
    data = io.BytesIO()
    preview.save(data, format="PNG", optimize=True)
    html = root / "ui.html"
    text, count = re.subn(
        r"window\.solaceLogoSource = '[^']*';",
        "window.solaceLogoSource = 'data:image/png;base64," + base64.b64encode(data.getvalue()).decode("ascii") + "';",
        html.read_text(encoding="utf-8"),
    )
    if count != 1:
        raise SystemExit(f"Expected one embedded logo, found {count}")
    html.write_text(text, encoding="utf-8")
    import sys
    sys.path.insert(0, str(root))
    import solace
    logos = {}
    for theme in solace.LOGO_COLORS:
        image = solace.theme_image(theme, root)
        image.thumbnail((96, 96), Image.Resampling.LANCZOS, reducing_gap=None)
        logos[theme] = solace.image_data_uri(image)
    (root / 'configs' / 'logos.json').write_text(json.dumps(logos, separators=(',', ':')), encoding='utf-8')
    print("Prepared solace.ico, solace-logo.png and embedded logo")


if __name__ == "__main__":
    main()
