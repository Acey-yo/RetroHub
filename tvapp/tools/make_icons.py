"""Erzeugt das randlose App-Symbol (PNG in res/drawable-*, nicht mipmap – sonst zeigt Fire TV
bei installierten APKs nur ein graues Ersatzsymbol). Aufruf aus tvapp/: python3 tools/make_icons.py"""
from pathlib import Path
from PIL import Image

RES = Path(__file__).resolve().parent.parent / "src" / "res"
bg = Image.open(RES / "drawable-nodpi" / "rh_launcher_bg.png").convert("RGBA")
fg = Image.open(RES / "drawable-nodpi" / "rh_launcher_fg.png").convert("RGBA")
mark = fg.crop(fg.getbbox())
S = bg.size[0]
w = int(S * 0.80)                      # Zeichen füllt 80 % der Breite
h = int(mark.height * w / mark.width)
mark = mark.resize((w, h), Image.LANCZOS)
full = bg.copy()
full.alpha_composite(mark, ((S - w) // 2, (S - h) // 2 + int(S * 0.02)))
full = full.convert("RGB")             # randlos, keine Transparenz
for folder, px in (("mdpi", 48), ("hdpi", 72), ("xhdpi", 96), ("xxhdpi", 144), ("xxxhdpi", 192)):
    d = RES / f"drawable-{folder}"
    d.mkdir(exist_ok=True)
    full.resize((px, px), Image.LANCZOS).save(d / "rh_icon.png")
full.save("/tmp/rh_icon_full.png")
print("ok")
