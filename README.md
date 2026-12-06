# Vejrgraf

**Weather forecast as a chart for Home Assistant, based on open data from DMI.**
*Vejrudsigt som graf i Home Assistant, baseret på åbne data fra DMI.*

![Example: the forecast for Aarhus](docs/example.png)

Vejrgraf draws a 2-day forecast chart for a place in Denmark and shows it as a **camera entity**, ready
for a picture card on any dashboard:

- 2-hourly weather symbols (sun/moon, clouds, rain, snow, fog), day and night by real sunrise/sunset
- temperature curve (red above 0 °C, blue below) with hourly precipitation bars: dark = expected,
  light = the upper range of the ensemble forecast (90th percentile)
- mean wind and gusts, plus wind direction arrows
- Danish day names and labels; scales adapt automatically to the forecast

## Installation

### Marketplace (Home Assistant 2026.11 or newer)
1. Settings → **Marketplace** → **Add from link** (top right).
2. GitHub link: `LarsenLP/ha-vejrgraf` → **Add**. If asked for the type, pick **Integration**.
3. Open **Vejrgraf** → **Install**, then restart Home Assistant when the repair asks for it.

On older versions with HACS: HACS → ⋮ → Custom repositories → the same link, type Integration.

### Manually
Copy `custom_components/vejrgraf` to `<config>/custom_components/vejrgraf` and restart Home Assistant.

## Setup
Settings → Devices & services → **Add integration** → **Vejrgraf**.

- Type a Danish town and pick it from the list ("← Søg igen" goes back to the search), or
- leave the field empty to use Home Assistant's home location. Nothing is then looked up online.

You get a device and a camera named **"Vejrgraf ⟨place⟩"**, e.g. `camera.vejrgraf_aarhus`. Add it
to a dashboard with a *Picture entity* card.

**Configure** (on the device page) to change:

| Option | Default | |
|---|---|---|
| Hours shown | 48 | 12–60 |
| Width × height | 767 × 432 | layout size in pixels; any size works, the charts share the height 60/40 |
| Scale | 2 | resolution multiplier: 2 gives a sharp 1534 × 864 PNG |

Changes redraw the image at once, without downloading anything.

## How it works
- **Forecast data:** DMI Open Data, forecast EDR API (`opendataapi.dmi.dk`), model HARMONIE DINI
  (`harmonie_dini_sf`, plus `harmonie_dini_eps_percentiles` for the upper-range bars). No API key.
- **Fair use:** DMI runs the model every 3 hours. Vejrgraf only downloads when a new run should be
  published (about 2¾ hours after its run time). It redraws every hour from the data it already has,
  so the timeline keeps moving. If DMI answers HTTP 429 (too many requests), it waits 15 minutes.
- **Town search:** [Open-Meteo's geocoding API](https://open-meteo.com/en/docs/geocoding-api)
  (GeoNames data), limited to Denmark. Only used while setting up, and only if you type a town.
- **Drawing:** pure Python with Pillow, which Home Assistant already includes, so nothing extra is
  installed. The Roboto font is bundled (Apache 2.0).

## Data and credit
The forecast data come from the **Danish Meteorological Institute (DMI)** and are licensed under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) ([DMI's terms](https://www.dmi.dk/friedata/dokumentation/terms-of-use)).
The chart is an adaptation: it carries the credit "Kilde: DMI", and the camera's attribution reads
"Data: DMI, CC BY 4.0 (bearbejdet)".

Vejrgraf is an independent project. It is **not made, endorsed or supported by DMI**.

## Development
```bash
python -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
python -m pytest
```
- `dev/live_test.py <town> <out.png>`: one real search, download and render (mind DMI's fair use).
- `dev/make_brand.py`: regenerates the icon in `custom_components/vejrgraf/brand/`.

## Licence
MIT; see [LICENSE](LICENSE). The bundled Roboto fonts are under the Apache License 2.0.
