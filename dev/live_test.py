"""One live run: geocode a town, fetch DMI once (2 requests, 5 s apart), render the PNG.

Usage (from the repository root, in a venv with homeassistant installed):
  python dev/live_test.py Aarhus <out.png>
Mind DMI's fair use: a burst gets HTTP 429 for ~10 minutes.
"""
import asyncio
import sys
import time
from pathlib import Path

import aiohttp

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from custom_components.vejrgraf import api, render  # noqa: E402


async def main(town: str, out: str) -> None:
    async with aiohttp.ClientSession() as session:
        places = await api.search_places(session, town)
        for p in places:
            print(f"{p.geonames_id:>9}  {p.label}  ({p.latitude:.4f}, {p.longitude:.4f})")
        p = places[0]
        t0 = time.perf_counter()
        f = await api.fetch_forecast(session, p.latitude, p.longitude)
        print(f"DMI: {len(f.times)} hours {f.times[0]} .. {f.times[-1]} in {time.perf_counter() - t0:.1f}s; "
              f"ensemble values: {sum(v == v for v in f.precip_hi)}")
    t0 = time.perf_counter()
    Path(out).write_bytes(render.render(f, p.latitude, p.longitude))
    print(f"rendered {out} in {time.perf_counter() - t0:.2f}s")


asyncio.run(main(sys.argv[1], sys.argv[2]))
