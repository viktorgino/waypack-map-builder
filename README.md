# Waypack map builder

Makes Waypack maps from OpenStreetMap data. A Waypack has everything a navigation app needs for one region without an internet connection.

| File | What it is for | Format |
| --- | --- | --- |
| `manifest.json` | Name, area, version and checksums | JSON |
| `tiles.pmtiles` | Drawing the map | PMTiles |
| `routing.tar` | Calculating routes | Valhalla tiles |
| `search.sqlite` | Finding addresses and places | SQLite |

For copying, all of them can be put into a single file that ends with `.waypack`. This builder doesn't make such a file yet.

## Making a map

You need Linux with Podman or Docker, and the data of the region from [Geofabrik](https://download.geofabrik.de/europe/united-kingdom.html). On Windows use the Linux of WSL.

```sh
git clone <address of this repository> waypack-map-builder
cd waypack-map-builder
curl -LO https://download.geofabrik.de/europe/united-kingdom/wales/wales-latest.osm.pbf
curl -L https://download.geofabrik.de/europe/united-kingdom/wales/wales-latest.osm.pbf.md5    # compare it:
md5sum wales-latest.osm.pbf
./build-region gb-wls wales-latest.osm.pbf out
```

The first run also makes the container image, and loads the [water polygons](https://osmdata.openstreetmap.de/data/water-polygons.html) of the whole world (0.9 GB) into `out/cache`. Afterwards there is:

| | |
| --- | --- |
| `out/gb-wls/<build>-car/` | The map, ready to be opened |
| `out/gb-wls/<build>-download/` | The same for a server, compressed |
| `out/gb-wls/<build>-report.json` | Time, memory and disk space of each step |
| `out/gb-wls/<build>-counts.json` | How many things of each kind are in the map, see [Regions](#regions) |
| `out/gb-wls/<build>-work/` | Only if something went wrong, for looking at it. The next run deletes it |

The build is the date of the data and two more digits. **A folder that ends with `-car` was checked completely.** If a check fails there is none, and the messages say why. A finished build is never changed; `--number 2` makes another one from the same data. Only one build of a region can run at a time.

If the water polygons are there already, `--water <file>` uses them instead of loading them. When this repository has changed, the next run makes a new image and the old one stays on the disk; `podman image prune` deletes the ones that nobody uses.

The map only works with a version of Navit that knows the format `waypack`.

### What it needs

Measured in a virtual machine with 3 processor cores and 6 GB of memory (England: see below), on a laptop that also did other work. The longest times are from when it was busy. The report of each build has these numbers for every step.

| | Wales | Scotland | England |
| --- | --- | --- | --- |
| Data | 150 MB | 332 MB | 1,730 MB |
| Time | 12 to 18 minutes | 32 to 63 minutes | 4 hours 50 minutes |
| Memory of the largest program | 2.3 GB | 3.3 GB | 12.1 GB |
| Disk space while it works | 0.9 GB | 2.1 GB | 10.6 GB |
| The map on the device | 246 MB | 518 MB | 2.83 GB |
| Its download | 161 MB | 356 MB | 1.72 GB |

The data, the water polygons (0.9 GB) and the image (0.5 GB, more while it is made) need disk space as well.

**England** was built with 12 GB of memory, 24 GB of swap space and one processor core. The programs that read the data into the memory of Python need the most: `extract` 11.5 GB and `index` 12.1 GB. Tilemaker took 9.6 GB. So a computer with 16 GB is enough, one with 8 GB isn't.

`check_content` doesn't accept a download of more than 1.5 times the `.bin` map of the same region, or 1.15 times the data if there is no such map. Now it is 1.30 times for Wales, 1.27 times for Scotland and 1.34 times for England.

**No file may have 2,000,000,000 bytes or more,** neither one of the download nor all of them as one `.waypack` file, because the maps are offered as files of a GitHub release. A build that gets larger stops as early as it knows it, mostly after the tiles. Then the region has to be split into several ones. From 1,900,000,000 on there is a warning.

Valhalla prints `NOT NULL constraint failed: admin_access` while it makes its list of countries. That does no harm: these are special rules for countries that aren't in the data.

## Regions

`regions/regions.json` has the list, at the moment Wales (`gb-wls`), Scotland (`gb-sct`) and England (`gb-eng`). A new one needs:

1. **An entry in the list:** names, countries, languages (the main one first), time zones, where the extract comes from, the number of its border relation in OpenStreetMap, and a new `routing_group`, so that nobody mixes its routing data with the one of another region. A new country also says on which side its people drive and what its postcodes look like. A region with several countries or time zones isn't possible yet, the build says so.
2. **Its outline,** `regions/<id>/outline.geojson`, made from the border relation:
   ```sh
   curl https://api.openstreetmap.org/api/0.6/relation/58437/full > relation.osm
   podman build --tag waypack-map-builder .
   podman run --rm --volume "$PWD/regions:/opt/waypack/regions" --volume "$PWD/relation.osm:/relation.osm:ro" \
       --entrypoint python3 waypack-map-builder -m waypack.outline gb-wls /relation.osm
   ```
3. **What is known about it,** `regions/<id>/checks.json`: towns, the counties of towns, addresses, lengths of routes, and points in the sea, on land and in lakes. They shouldn't come from OpenStreetMap, because they are there to find mistakes in it and in this program.
4. **After its first good build,** `regions/<id>/counts.json`, a copy of `<build>-counts.json`. The next builds stop if there is over 20 % less of something, or if a part of the download is over 20 % larger. If a change is right, a new copy has to replace the old one.

## How it works

`build-region` starts `waypack/build.py` in the container, which runs these programs one after the other. Each can also be started alone, the first lines of its file say how.

| Program | What it does |
| --- | --- |
| `extract` | Reads the places, streets, addresses and points of interest from the data |
| `index` | Makes the search index from them |
| `sea` | Cuts the sea out of the water polygons |
| `tiles` | Runs Tilemaker, and puts its tiles into the right order |
| `routing` | Runs Valhalla, and puts its tiles into one file |
| `manifest` | Compresses the files for the download, and describes everything |
| `check_package` | Checks the files like an app has to do before it opens them |
| `check_content` | Checks that nothing is missing: all places, 1,000 random addresses, known towns, counties and routes, the sea, how much there is of everything, the size |

What is on the map is decided in `profile/`: `rules.txt` says which tags become which type, `levels.txt` from which zoom level a type and its name are there, and `tiles.lua` does it.

**Two builds from the same data are the same,** byte by byte, except for the time in `created` of the manifest. With `SOURCE_DATE_EPOCH=<seconds>` that is the same as well. Tilemaker and Valhalla only get one thread for this, with several the results were different.

**Tests** of the programs, without a map:

```sh
podman run --rm --entrypoint python3 waypack-map-builder -m unittest discover -s /opt/waypack/tests
```

## Licences

The programs are under the GNU General Public License, version 2 only, see `LICENSE`. The rules for the types of items, the words of the search and the lists of house numbers follow [Navit](https://github.com/navit-gps/navit), Copyright 2005 - 2026 Navit Team.

`waypack/extract.py` and `waypack/valhalla_tiles.py` are programs of their own, because the libraries that they use have parts under the Apache License 2.0. They have no code of Navit, and may be combined with these libraries.

The maps are made from data of [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, which is available under the [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/) (ODbL) 1.0. **Whoever shares a map has to keep this notice and offer the map under the same licence.** The outlines in `regions/` are such data as well.

The image has these programs, each under its own licence: [Tilemaker](https://github.com/systemed/tilemaker) (FTWPL), [Valhalla](https://github.com/valhalla/valhalla) (MIT), [Osmium](https://osmcode.org/) (GPL 3 and Boost), and packages of [Debian](https://www.debian.org/).
