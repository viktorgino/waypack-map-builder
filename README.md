# Waypack map builder

Makes Waypack maps from OpenStreetMap data. A Waypack has everything a navigation app needs for one region without an internet connection.

| File | What it is for | Format |
| --- | --- | --- |
| `manifest.json` | Name, area, version and checksums | JSON |
| `tiles.pmtiles` | Drawing the map | PMTiles |
| `routing.tar` | Calculating routes | Valhalla tiles |
| `search.sqlite` | Finding addresses and places | SQLite |

For copying, all of them can be put into a single file that ends with `.waypack`.

## Status

Nothing works yet. Scotland is planned as the first region, then England.
