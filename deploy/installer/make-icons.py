"""
Build the square app icons from the wide company wordmark.

Uses the company-supplied icon artwork (deploy/installer/assets/desktop-icon.png) exactly
as supplied: no re-layout or recolouring. Windows .ico and web icons sit on a white tile (the artwork's letters are transparent).

Writes:
  deploy/installer/assets/hub.ico                    Windows shortcuts / installer / exes
  access-hub/static/icons/{icon-192,icon-512,icon-maskable-512,apple-touch-icon}.png
  inventory/frontend/public/icons/{icon-192,icon-512}.png   (worker PWA; build-web copies to webroot)
  deploy/webroot/icons/{icon-192,icon-512}.png, deploy/webroot/favicon.ico  (current bundle)

    python deploy/installer/make-icons.py
"""
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "deploy" / "installer" / "assets" / "desktop-icon.png"   # the company-supplied icon artwork
WHITE = (255, 255, 255, 255)


def trim(im: Image.Image) -> Image.Image:
    return im.crop(im.getchannel("A").point(lambda a: 255 if a > 8 else 0).getbbox())


def stacked() -> Image.Image:
    """The company icon artwork, unaltered apart from trimming its empty margin."""
    return trim(Image.open(SRC).convert("RGBA"))


def square(size: int, fill: float, background=WHITE) -> Image.Image:
    mark = stacked()
    box = round(size * fill)
    scale = min(box / mark.width, box / mark.height)
    mark = mark.resize((round(mark.width * scale), round(mark.height * scale)), Image.LANCZOS)
    canvas = Image.new("RGBA", (size, size), background)
    canvas.alpha_composite(mark, ((size - mark.width) // 2, (size - mark.height) // 2))
    return canvas


def tile(size: int, fill: float) -> Image.Image:
    """White rounded tile for Windows icons: the artwork's letters are transparent, so on a
    coloured desktop wallpaper they would show the wallpaper through. The tile keeps them white."""
    from PIL import ImageDraw
    base = square(size, fill, WHITE)
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size - 1, size - 1), radius=round(size * 0.16), fill=255)
    out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    out.paste(base, (0, 0), mask)
    return out


def save(img: Image.Image, *paths: Path) -> None:
    for p in paths:
        p.parent.mkdir(parents=True, exist_ok=True)
        img.save(p)


i512, i192, i180 = square(512, 0.90), square(192, 0.90), square(180, 0.90)
maskable = square(512, 0.62)   # Android crops maskable icons to a circle/squircle: keep inside the safe zone

static = ROOT / "access-hub" / "static" / "icons"
save(i512, static / "icon-512.png")
save(i192, static / "icon-192.png")
save(i180, static / "apple-touch-icon.png")
save(maskable, static / "icon-maskable-512.png")
for d in (ROOT / "inventory" / "frontend" / "public" / "icons", ROOT / "deploy" / "webroot" / "icons"):
    save(i512, d / "icon-512.png")
    save(i192, d / "icon-192.png")

ico = ROOT / "deploy" / "installer" / "assets" / "hub.ico"
ico.parent.mkdir(parents=True, exist_ok=True)
tile(256, 0.92).save(ico, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
tile(64, 0.92).save(ROOT / "deploy" / "webroot" / "favicon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64)])
print("icons written")
