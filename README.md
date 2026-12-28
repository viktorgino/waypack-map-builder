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

You need Linux with Podman or Docker (tried on Debian and Ubuntu), and the data of the region from [Geofabrik](https://download.geofabrik.de/europe/united-kingdom.html). On Windows use the Linux of WSL.

```sh
git clone <address of this repository> waypack-map-builder
cd waypack-map-builder
extract=$(./load-extract gb-wls data)    # the newest data, and compares its checksum
./build-region gb-wls "$extract" out
```

The first run also makes the container image, and loads the [water polygons](https://osmdata.openstreetmap.de/data/water-polygons.html) of the whole world (0.9 GB) into `out/cache`. Afterwards there is:

| | |
| --- | --- |
| `out/gb-wls/<build>-car/` | The map, ready to be opened |
| `out/gb-wls/<build>-download/` | The same for a server, compressed |
| `out/gb-wls/<build>-report.json` | Time, memory and disk space of each step |
| `out/gb-wls/<build>-counts.json` | How many things of each kind are in the map, see [Regions](#regions) |
| `out/gb-wls/<build>-work/` | Only if something went wrong, for looking at it. The next run deletes it |

The build is the date of the data and two more digits. **A folder that ends with `-car` was checked completely.** If a check fails there is none, and the messages say why. A finished build is never changed; `--number 2` makes another one from the same data, and `--replace` deletes the old one first. Only one build of a region can run at a time.

If the water polygons are there already, `--water <file>` uses them instead of loading them.

**Old images:** when this repository has changed, the next run makes a new image, and the old one stays on the disk. `podman image prune` deletes the ones without a name. If `Dockerfile` has changed, the old programs have a name as well, 0.6 GB for each version:

```sh
podman images localhost/waypack-programs                # the newest one is the first
podman rmi localhost/waypack-programs:<tag of an old one>
```

The map only works with a version of Navit that knows the format `waypack`.

**To offer maps to others,** `./publish` makes a signed folder for a web server or for the releases of a GitHub repository, see [PUBLISHING.md](PUBLISHING.md).

### Trying a change

The Isle of Man is a real region, and small enough to be built after each change:

```sh
./test-region
```

This runs the tests of the programs, builds the map with all checks, and puts it into `out/im/`. **It takes two to three minutes.** Only the first time it takes 10 to 15 minutes, because the image with Tilemaker and Valhalla has to be made, and 320 MB have to be loaded for it. It needs 3 GB of memory and 3 GB of disk space.

- **The data is always the same,** so the map only changes if the program does. It is the extract of 1 January 2026 (6 MB), because Geofabrik keeps the ones of this day for years and deletes others after some months. Its checksum is in `test-region`.
- **The sea** comes from `tests/isle-of-man/water-polygons.zip`. That is the part around the island of the water polygons of 24 December 2026, made with `waypack/water_part.py`. The sea is the same as with the whole file, byte by byte.
- **Is the map still the same?** Keep the folder of the first run under another name, and compare: `diff -r before/2026010101-car out/im/2026010101-car`. After a change that should only make something faster or nicer to read, nothing may differ.
- **If you add or remove something on purpose,** the check may say that there is less than in the earlier build. Then replace `regions/im/counts.json` with the file that it names, and say why in the commit.

For a map of today use `build-region` like for any other region, with [this data](https://download.geofabrik.de/europe/isle-of-man.html).

**On GitHub** the same runs for each push and each pull request, see `.github/workflows/ci.yml`. It builds the map twice and compares the two. The map can be downloaded for a week, at the bottom of the page of the run. The image and the data are kept in the cache of GitHub, so they are only made or loaded again if `Dockerfile` or `test-region` have changed, or if nobody has used them for a week. For the other regions see [Building on GitHub](#building-on-github).

### What it needs

Measured in a virtual machine with 3 processor cores and 6 GB of memory (England: see below), on a laptop that also did other work. The longest times are from when it was busy. The report of each build has these numbers for every step.

| | Wales | Scotland | England |
| --- | --- | --- | --- |
| Data | 150 MB | 332 MB | 1,730 MB |
| Time | 12 to 18 minutes | 32 to 63 minutes | 4 hours 50 minutes |
| Memory | 4.2 GB | 4.9 GB | 12.1 GB |
| Disk space while it works | 0.9 GB | 2.1 GB | 10.6 GB |
| The map on the device | 246 MB | 518 MB | 2.83 GB |
| Its download | 161 MB | 356 MB | 1.72 GB |

The data, the water polygons (0.9 GB) and the image (0.6 GB, more while it is made) need disk space as well.

**4 GB of memory are not enough** even for Wales. At the end `check_content` lets `osmium` cut out the data of some tiles. That takes 3.9 GB for each of these regions, because `osmium` has a list with room for the numbers of all points in OpenStreetMap. The report has the largest single program, so its number is a bit lower.

**England** was built with 12 GB of memory, 24 GB of swap space and one processor core. The programs that read the data into the memory of Python need the most: `extract` 11.5 GB and `index` 12.1 GB. Tilemaker took 9.6 GB. So a computer with 16 GB is enough, one with 8 GB isn't.

`check_content` doesn't accept a download of more than 1.5 times the `.bin` map of the same region, or 1.15 times the data and 1 MB if there is no such map. Now it is 1.30 times for Wales, 1.27 times for Scotland and 1.34 times for England.

**No file may have 2,000,000,000 bytes or more,** neither one of the download nor all of them as one `.waypack` file, because the maps are offered as files of a GitHub release. A build that gets larger stops as early as it knows it, mostly after the tiles. Then the region has to be split into several ones. From 1,900,000,000 on there is a warning.

Valhalla prints `NOT NULL constraint failed: admin_access` while it makes its list of countries. That does no harm: these are special rules for countries that aren't in the data.

### Building on GitHub

`.github/workflows/map.yml` builds the map of any region on the computers of GitHub, which are free for public repositories. There are two ways to start it:

- **"Run workflow"** on the page of the workflow *Map*, with the id of the region. GitHub only shows it if the file is in the default branch.
- **Push a branch** with the name `maps/<region>`: `git push origin HEAD:maps/gb-wls`

At the bottom of the page of the run there is the map for a week, for people with a GitHub account. It has the `-download` folder, the report and the counts. **Nothing is published or signed,** [PUBLISHING.md](PUBLISHING.md) says how to go on with it.

**Several computers for one map:** one of GitHub has 16 GB of memory and stops after six hours, which is only just enough for England. The search index, the tiles and the routes don't need each other, so three computers make them at the same time, and a fourth one makes the map of them. That also works without GitHub:

```sh
./build-region gb-eng "$extract" out --only tiles      # the same with search and routing
./build-region gb-eng "$extract" out --only finish     # when all three are in out/gb-eng/<build>-parts
```

The result is the same as from a single computer. All of them need the same version of this repository and the same data.

## Regions

`regions/regions.json` has the list, at the moment Wales (`gb-wls`), Scotland (`gb-sct`), England (`gb-eng`) and the Isle of Man (`im`). A new one needs:

1. **An entry in the list:** names, the group that it belongs to (`parent`, another entry in `groups`, and a group can be in another one), countries, languages (the main one first), time zones, where the extract comes from, the number of its border relation in OpenStreetMap, and a new `routing_group`, so that nobody mixes its routing data with the one of another region. A new country also says on which side its people drive, whether its signs with speed limits are in `mph` or `km/h`, and what its postcodes look like. If Valhalla says that a time zone "can't be resolved", `timezone_links` needs the name of the one that it belongs to: `Europe/Isle_of_Man` always has the same time as `Europe/London`. A region with several countries or time zones isn't possible yet, the build says so. `profile/networks.txt` needs rules for the road numbers of a new country.
2. **Its outline,** `regions/<id>/outline.geojson`, made from the border relation:
   ```sh
   curl https://api.openstreetmap.org/api/0.6/relation/58437/full > relation.osm
   ./make-image
   podman run --rm --security-opt label=disable --volume "$PWD/regions:/opt/waypack/regions" --volume "$PWD/relation.osm:/relation.osm:ro" \
       --entrypoint python3 waypack-map-builder -m waypack.outline gb-wls /relation.osm
   ```
3. **What is known about it,** `regions/<id>/checks.json`: towns, the counties of towns, addresses, lengths of routes, speed limits, roads and what kind of number they have, places with their opening hours, and points in the sea, on land and in lakes. They shouldn't come from OpenStreetMap, because they are there to find mistakes in it and in this program. `sources` says where they are from.

   `regions/<id>/known.json` has 30 to 100 more: addresses, postcodes, junctions, stations, lakes and others, each with a position from another source and how many metres the map may be away from it. It looks like this, the names of the groups are free:
   ```json
   {
     "source": "where all of this is from",
     "addresses": [["58", "Cathedral Road", "Cardiff", 51.4855, -3.1936, 300]],
     "postcodes": [["CF10 4UW", 51.4696, -3.1632, 300]],
     "names": {"islands": [["Skomer", 51.7375, -5.295, 1500, "place=island"]]},
     "texts": {"stations": [["Cardiff Central", 51.4755, -3.178, 800, "railway=station"]]},
     "positions": [["Cardiff", 51.4755, -3.178]]
   }
   ```
   `names` have to be there exactly like that, as the main name or another one. For `texts` it is enough if something has all of the words. The tag at the end can be left out. It says what has to have the name, otherwise a street called "Cardiff Central" would be enough. `positions` are in this town. `names`, `texts` and `positions` have to be there, but can be empty.

   Any of them can disappear because a mapper has changed something. So three may be missing, or a tenth of all if that is more, and of each group one, or a third if that is more. The check prints each missing one. **With more of them the build stops.** A group with only one entry never stops it. The build reads both files before it starts, so a forgotten part doesn't cost hours.

   Routes in `checks.json` can have the usual minutes behind their length, then the time of the route has to be 0.7 to 1.35 times as long.
4. **After its first good build,** `regions/<id>/counts.json`, a copy of `<build>-counts.json`. The next builds stop if there is over 20 % less of something, if a rare attribute like `min_height` is gone completely, or if a part of the download is over 20 % larger. The points of interest are compared for each tag that is there at least 20 times. Common things, and what a driver is told about, are also compared with the data, which works for the first build as well. If a change is right, a new copy has to replace the old one.

## How it works

`build-region` starts `waypack/build.py` in the container, which runs these programs one after the other. Each can also be started alone, the first lines of its file say how.

| Program | What it does |
| --- | --- |
| `extract` | Reads the places, streets, addresses and points of interest from the data |
| `index` | Makes the search index from them |
| `interpolation` | Is used by `index`: the house numbers between two known ones |
| `landmarks` | Is used by `index`: bridges, tunnels, crossroads, service areas, lakes and small islands |
| `hours` | Is started by `index` and `alerts`: evaluates the opening hours |
| `plugs` | Is used by `index`: the plugs and powers of the charging stations |
| `sea` | Cuts the sea out of the water polygons |
| `alerts` | Finds out what Tilemaker can't know about cameras, school zones and trams, because more than one object says it |
| `tiles` | Runs Tilemaker, and puts its tiles into the right order |
| `routing` | Runs Valhalla, and puts its tiles into one file |
| `manifest` | Compresses the files for the download, and describes everything |
| `check_package` | Checks the files like an app has to do before it opens them |
| `check_content` | Checks that nothing is missing: all places, 1,000 random addresses, known towns, addresses, junctions and stations, counties, routes and road numbers, the sea, borders, the areas in 500 random tiles, opening hours, how much there is of everything, the size |

What is on the map is decided in `profile/`: `rules.txt` says which tags become which type, `levels.txt` from which zoom level a type and its name are there, and `tiles.lua` does it. Names are there as they are on site, and in the languages of the region and in English where these are different. Towns and cities also have the names in the other languages of Navit, `languages.txt`.

### What is changed in Tilemaker

Tilemaker 3.2.0 loses areas and parts of lines without a word. The `Dockerfile` corrects that with `tilemaker.patch`, in three places:

| What was wrong | In the maps | What is different now |
| --- | --- | --- |
| When an area is rounded to the units of a tile, two of its corners can become the same point. If they were the first two, Tilemaker took the area for a tiny loop when its line came back to them, and dropped it. | Fields, holes in woods, and the sea where the edge of a tile cuts it, up to 80 % of a tile | A loop is only dropped if it is smaller than 16 square units, that is 2 square metres in Wales |
| If an area goes out of a tile and comes back, Tilemaker may let the Boost library cut it again. That can lose parts or return them twice. | Areas whose parts have a common border, like large mud flats | If the result has another size than the first cut, the first one stays. It is only untidy outside of the tile |
| To find the tiles of a line, it went from the middle of the first tile to the middle of the last one. The line itself can go through others. | Gaps of a whole tile in long straight lines, like ferries | It follows the line |

In Wales 821 of 1,303,175 pieces of areas at level 14 were missing, had another shape or were there twice, and the sea was missing in 35 tiles off the coast, up to 75 % of a tile. Now it is 26, and no sea. These 26 are areas that are mapped wrong, for example with two outer lines that cover each other, and Tilemaker and osmium understand them differently. On the Isle of Man it was 75 of 56,635, and now there is none. Most of it is hard to see in an app, but the mud flats east of Newport had a wedge of open water with straight edges.

A part of the first correction is in Tilemaker already ([#933](https://github.com/systemed/tilemaker/pull/933)), but there is no version after 3.2.0 yet (December 2026). **When there is one,** take the patch out of the `Dockerfile` and run the tests: the class `Shapes` in `tests/test_lost_areas.py` has a small example of each fault, and fails as long as one of them is there. **If you change the patch,** its checksum in the `Dockerfile` has to be changed as well.

`check_content` compares the areas in 500 random tiles with the data, and stops if more are different than the few that are mapped wrong. It finds areas that are missing, also if the map doesn't have their tile at all, that have another shape, and that are there twice, completely or in parts. This compares all tiles and lists the differences, which takes two minutes for the Isle of Man and half an hour for Wales:

```sh
podman run --rm --security-opt label=disable --volume "$PWD:/data:ro" --entrypoint python3 waypack-map-builder \
    -m waypack.lost_areas /data/<extract.osm.pbf> /data/<tiles.pmtiles>
```

### Road numbers

For a shield, a map has to know more than the number: the A470 in Wales has a green one, the A4061 a white one. So each street with a `ref` also has a `network`, like `gb:primary-route` or `gb:a-road`. With several numbers it has several networks in the same order, `A483;A5` and `gb:primary-route;gb:primary-route`. **It says what the road is, not which colours its shield has,** the app decides that.

OpenStreetMap has a place for this, the route relations, but in Great Britain hardly any of them says it: of 10,499 parts of white A roads in Wales not a single one. The class of the road and the form of the number do. How, is different in each country, so `profile/networks.txt` has the rules for each one. If no rule fits there is no network, for example on slip roads with an A number, where about 5 % would be wrong. For a country without rules the network of the route relation is used, if there is one and no other relation with the same number contradicts it.

### Buildings, limits and lanes

`height`, `min_height`, `levels`, `min_level`, `maxspeed` (always km/h) and `lanes` are only there if OpenStreetMap has them in a form that can be read in one way only: `30 ft`, `6'6"`, `10,5` and `20 mph` are converted, `approx 10`, `10-12`, `1,200`, a building of 2,000 m or a limit of 400 are left out. `building` is one of five words for buildings without a height, see `profile/buildings.txt`.

An object gets the types of the rule that fits best, but whatever has `building=*` is a building as well. A garage that is mapped as a car park is there twice, as `poly_car_parking` and as `poly_building`.

`tunnel` is for `tunnel=yes`, not for a passage through a building. Waterways in a culvert have it as well, but below level 14 only if it is long enough to be seen there, 25 m at level 12 and 100 m at level 10. Otherwise each river would be in pieces.

### Alerts for the driver

An app can tell the driver about level crossings, cameras and schools in time. At level 14 the map has what it needs for that besides the point or the line. All of these are only there if OpenStreetMap is clear about them:

| Attribute | Of what | Values |
| --- | --- | --- |
| `barrier` | level crossings (`poi_level_crossing`) | `no`, or `yes` for barriers or gates of any kind |
| `maxspeed` | cameras (`tec_common`) | The limit in km/h: `30 mph` is 48 |
| `direction` | cameras | Into which direction the vehicles **drive** that are measured: whole degrees from north, clockwise, 0 to 359 |
| `enforcement` | cameras that aren't for the speed at their place | `average_speed` or `traffic_signals` |
| `hazard` | streets | `school_zone` |
| `hours` | streets with a `hazard` | When the zone counts, in the format of the [opening hours](#opening-hours) |
| `service` | railways | `yard` or `siding` |
| `tram` | light rails (`rail_light`) | yes, if it is a tram |

The numbers are from Great Britain (data of November and December 2026):

- **Level crossings:** 3,085 of 8,640 say something about barriers, 820 of them `no`. It is nearly always the tag `crossing:barrier`, and if `barrier=lift_gate` contradicts it there is no `barrier`. Older tags like `level_crossing=automatic_barrier` or `barrier=gate` add 17, and `crossing=uncontrolled` isn't used, because some of these have barriers. **Each street has a point of its own where it goes through a level crossing,** so an app can tell it from a street on a bridge over it. That's true for all 7,710 crossings that a street for cars goes through. 473 others are for paths only, and at 457 OpenStreetMap has no street or path at all.
- **Cameras:** 3,505 are on the map, and 2,068 have a `maxspeed`: 1,844 say it themselves, the others get it from their relation (`type=enforcement`). A limit without a unit is in km/h in OpenStreetMap. But in a country with signs in mph most of these are a forgotten "mph", so there the number only counts if it is a sign in km/h, like 64 or 80. A limit that no sign has, like 96 mph, is left out as well.
- **The `direction` of a camera** only comes from a relation that says from where to where, 368 have one. The tag `direction` of the camera itself isn't used for it: it says where the camera looks, and compared with the relations one in four is turned around. No `direction` means both, or that nobody knows it. It is also left out if the camera itself says that it is for both, and if the nearest street is a one-way street in the other direction (6 cameras). Then there is a mistake in OpenStreetMap, and an app would tell nobody about the camera.
- **440 cameras are for the average speed on a longer way,** and 53 only for traffic lights. They are `tec_common` like the others, but have `enforcement`. Mappers write that into many different tags, also into names and notes. A camera for both, speed and lights, counts as one for the speed.
- **School zones:** 490 streets. 206 say it themselves (`hazard=school_zone` or `maxspeed:variable=school_zone`). The others only have a lower limit with a condition (`maxspeed:conditional`), and a school within 500 m if the condition is a light or a sign, or within 100 m if it is a time from Monday to Friday during the day. A street that goes on with the same times is a part of the zone as well.
- **When a school zone counts:** nearly all of the ones in Great Britain say "20 mph when the lights flash", only 7 have times. On the Isle of Man all 32 have them, with lights as well: `20 mph @ ((Mo-Fr 08:20-09:15, 15:10-16:30; SH off) AND signal)`. Then `hours` has the times, because the zone never counts outside of them. A zone without `hours` counts when the lights are on or at times that nobody knows. It is up to the app to choose the usual hours of schools.
- **Trams:** a light rail is one if there are at least three tram stops or tram crossings (`railway=tram_stop`, `tram_crossing`, `tram_level_crossing`) somewhere in its network, and more of them than level crossings. In Great Britain that is Manchester with 885 of them, the metro of Newcastle and the Docklands Light Railway have none. The electric railway of the Isle of Man isn't one: it has 14, but also 128 level crossings, many of them on open roads. The track of a tram can also be beside the street, so it doesn't matter where it is. `railway=tram` has its own type, and tram crossings never become level crossings. But in Manchester 124 crossings of trams are tagged as level crossings, and `tram` is how an app can tell them.

### Borders

The borders of countries and states are the ways of their relations (`admin_level` 2, 3 and 4). Those at sea are left out, they have the tag `maritime=yes` or are the coastline.

**The relations have to be of `type=boundary`.** Tilemaker says nothing about the members of those with `type=multipolygon`, so a country that is mapped like that would have no border. `check_content` looks for up to 500 borders of the data on the map and stops then. The best way out is to correct the relation in OpenStreetMap.

### Addresses

**House numbers between two known ones:** in some streets OpenStreetMap only has a line from number 10 to number 20, with `addr:interpolation=even`. `interpolation` calculates the ones between them, at equal distances. A missing number is better than a wrong one, so this has to fit:

- Both ends have numbers without letters, in the same street, and the difference between them fits `even`, `odd`, `all` or the number that the tag has. Lines with `alphabetic` (12a to 12f) are left out: there are four in Scotland and 312 in England, and the format can only mark plain numbers as calculated.
- The part of the line between them has at most 500 m, and 1 to 40 m for each number. In Great Britain 99 % have 1.2 to 29 m. Less than a metre means that somebody has mixed up something, once 683 numbers were on 18 m.
- A number that is in the data itself always wins, also as a part of `9-11`, `9,10,11` or as `10a`. It also wins if it is up to 1 km away in a street with the same name, because a street through two districts is there twice, or up to 20 m away in any other street, because then only the name of the street is written in another way.

In the list of the houses these entries have the kind 2, the one for an estimated position. Navit knows it since the first version of the format: it says that the place is approximate, and doesn't use the number for the address of a place that somebody has tapped. Wales has 1,000 of them and Scotland 600. England would get up to 145,000, about 3 % of its numbers.

**Numbers without a street:** 11,000 in Wales, 10,000 in Scotland and 150,000 in England don't say in which street they are. The best evidence decides:

| | Right for numbers whose street was hidden | The same if all numbers around them were hidden as well |
| --- | --- | --- |
| The tag `addr:substreet`. Without `addr:place` also `addr:parentstreet`, and relations with the street and its houses | | |
| At least 80 % of the houses with the same postcode are in this street | 99.3 % | 97.3 % |
| The next house is less than 20 m away | 97.5 % | 86.7 % |
| It is the nearest street for at least 70 % of the houses with the same postcode | | 95.5 % |
| The nearest street, up to 50 m away | 80.3 % | 80.8 % |
| **All together** | **98.3 %** | **92.1 %** |
| Only the nearest street, as before | 87.5 % | 86.9 % |

That was tried with 20,000 numbers of Wales, and with other ones for the second column. It is the same in towns, villages and in the country. But the numbers that really lack a street often lack the postcode as well: better evidence than the nearest street decides about 2,800 of 9,600 in Wales. Between 50 and 100 m only half of the nearest streets are right, so these numbers have none. Such a number is never used for the town of a street, nor for the address of a point of interest.

If the best street already has a house with this number, the other one is left out. The next best street would be right for only 32 % of these in single trials, and for 54 % if all numbers around are hidden as well. Often it is the same house twice, or OpenStreetMap has the same number twice in a long street. Wales loses 300 numbers of 11,000 by this, they are still on the map.

**Villages without streets:** `addr:place` instead of `addr:street` means that the houses of a place have numbers of their own. A court, a terrace or an industrial estate is one as well: number 3 of a court is not number 3 of the street beside it, even if that is there as `addr:parentstreet`. The index has a "street" with the name of the place for them, because the format has numbers only there. If the name is the one of a town, only the street is missing in the address, and it is treated like the others without one.

### Bridges, crossroads, lakes and small islands

These have no address and often no point in the data, but people drive to them. `landmarks` adds what isn't there already as a street or a point of interest with the same name:

- **Bridges** of 50 m or more, and shorter ones with an article in Wikipedia. Each canal has a bridge with a name every few hundred metres, nobody would look for them. Many of these have an entry in Wikidata, so that isn't enough.
- **Tunnels** of the same length, if a road or a path goes through them. If only the outline of a tunnel has a name, there has to be a road with `tunnel=yes` in it.
- **Crossroads and junctions with a name** (`junction=yes`, or a relation with `type=junction`), like "Four Lane Ends". Roundabouts have their names as streets, and the exits of motorways are found as `M4 J33`, `J33` or `M4 Junction 33`.
- **Service areas** at motorways and other large roads, also as `M4 services`, and with the name on the signs, which doesn't have the company in front of it.
- **Lakes** of 300 m or more, but no rivers, canals and docks.
- **Islands and rocks** that only have a name on their coastline. Bays, beaches, headlands and other islands are in the data as things of their own.

### Opening hours

OpenStreetMap has opening hours as a text like `Mo-Fr 09:00-17:00; Dec 25 off`, and mappers write it in thousands of ways. An app on a small device shouldn't have to understand all of them, so `hours` turns each text into the open minutes of a week, with seasons if there are any. [KOpeningHours](https://invent.kde.org/libraries/kopeninghours) reads the texts. The 110,000 of them in England take less than half a minute.

**It never guesses.** An app says "closed" or "open until 17:00" because of this, so there are three results:

| | Examples |
| --- | --- |
| Exact | Days, times, over midnight, seasons, single days of each year, always open |
| With `!`, on some days it may differ | Public and school holidays, "the first Saturday of the month", Easter, days of a certain year, "ring the bell" |
| None, only the text is shown | Sunrise and sunset, `17:00+`, "by appointment", days without times also if they say `open`, `09:00-05:00` for an office, two rules that contradict each other like `Mo-Sa 09:00-17:30, Sa 09:00-12:30`, and what isn't understood |

Easter, and closures like `2026 Dec 24-2027 Jan 04 off`, are in the hours as they are in the year after the date of the data. Small shops are often open after midnight, so `09:00-02:00` is believed for them like for a bar, but not for a supermarket or a bank.

The log of `index` says how many places have which result. `share` in `checks.json` is the least that have to be evaluated.

### Charging stations

Mappers write the power of a charger as `50 kW`, `50kW`, `50`, `50000` or `350 kW;40 kW`. `plugs` makes one text of all plugs, like `ccs:350,type2:22`, so that an app can look for "CCS with 50 kW or more". A power that can't be read or that isn't possible, like `32 A`, 150 kW for Type 2 or 2 kW for CCS, is left out, and the log of `index` lists these. The tags of OpenStreetMap are still there as well.

**Two builds from the same data are the same,** byte by byte, except for the time in `created` of the manifest. With `SOURCE_DATE_EPOCH=<seconds>` that is the same as well, it can't be before the time of the data. Tilemaker and Valhalla only get one thread for this, with several the results were different.

**A secret key doesn't belong into this repository.** `check-no-keys` looks for files that could be one, and `test-region` runs it. Git can do that before each commit: `ln -s ../../check-no-keys .git/hooks/pre-commit`

**Tests** of the programs, without a map (`test-region` runs them as well):

```sh
./make-image
podman run --rm --entrypoint python3 waypack-map-builder -m unittest discover -s /opt/waypack/tests
```

## Licences

The programs are under the GNU General Public License, version 2 only, see `LICENSE`. The rules for the types of items, the words of the search and the lists of house numbers follow [Navit](https://github.com/navit-gps/navit), Copyright 2005 - 2026 Navit Team.

`waypack/extract.py` and `waypack/valhalla_tiles.py` are programs of their own, because the libraries that they use have parts under the Apache License 2.0. They have no code of Navit, and may be combined with these libraries.

The maps are made from data of [OpenStreetMap](https://www.openstreetmap.org/copyright), © OpenStreetMap contributors, which is available under the [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/) (ODbL) 1.0. **Whoever shares a map has to keep this notice and offer the map under the same licence.** The outlines in `regions/` and the sea in `tests/isle-of-man/` are such data as well.

The image has these programs, each under its own licence: [Tilemaker](https://github.com/systemed/tilemaker) (FTWPL, [with changes](#what-is-changed-in-tilemaker) under the same licence), [Valhalla](https://github.com/valhalla/valhalla) (MIT), [Osmium](https://osmcode.org/) (GPL 3 and Boost), [KOpeningHours](https://invent.kde.org/libraries/kopeninghours) (LGPL 2 or later), Qt (LGPL 3 or GPL 2, used here under GPL 2), and packages of [Debian](https://www.debian.org/).
