"""Draw the integration's brand icon (brand/icon.png 256 px, icon@2x.png 512 px).

Uses the forecast image's own "partly cloudy" symbol, scaled up. Run from this folder:
  python dev/make_brand.py
"""
import importlib.util
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent.parent
pkg = HERE / "custom_components" / "vejrgraf"
spec = importlib.util.spec_from_file_location("render", pkg / "render.py")
render = importlib.util.module_from_spec(spec)
sys.modules["render"] = render
spec.loader.exec_module(render)

LAYOUT = 34          # draw the symbol as in the chart (34 layout px square)...
K = 64               # ...at 64 canvas px per layout px, then reduce
canvas = Image.new("RGBA", (LAYOUT * K, LAYOUT * K), (0, 0, 0, 0))
pen = render._Pen(canvas, K)
ip = render._IconPen(pen, LAYOUT / 2, LAYOUT / 2, LAYOUT)
render.draw_icon(ip, 0.11, -0.2, 1.05, "partly", True)  # centred in the square

out = pkg / "brand"
out.mkdir(exist_ok=True)
for name, px in (("icon.png", 256), ("icon@2x.png", 512)):
    canvas.resize((px, px), Image.Resampling.LANCZOS).save(out / name, optimize=True)
    print("wrote", out / name)
