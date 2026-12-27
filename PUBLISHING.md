# Offering maps to others

This is the way from finished maps to a folder that any web server can offer, for example the releases of a GitHub repository. Navit then shows the maps in its list, loads them and keeps them up to date. It can be your own maps with your own key: nobody has to be asked for that.

`./publish` makes the folder, signs it and checks it. **It doesn't upload anything,** and it has no access to the network.

## Once: your key

Navit only installs what is signed. Your key says that an update comes from the same person as the map before, not who that is.

```sh
mkdir -p ~/keys
./publish key ~/keys/maps.key
```

It asks for a password with at least 12 characters, and explains how to keep the file. **Read that,** nobody can bring back a lost key. The public key is in `~/keys/maps.key.pub`. If your maps are for many people, make a second key now and keep it in another place, see [Another key](#another-key).

`publish` refuses a key that other users of the computer can read, and one that is in a repository. The disk of Windows has no such rights in WSL (`/mnt/c`), so keep the key in the folder of your Linux user. Most USB sticks have none either: they are good for a copy, but to use it, copy it back into your home folder and say `chmod 600 <file>`.

## The first maps

The [README](README.md#making-a-map) says how to make a map. For a try, `./test-region` makes the one of the Isle of Man in some minutes. For each map there is a folder that ends with `-download`:

```sh
./test-region
./publish folder maps-1 --first --maker "Example Maps" out/im/2026010101-download
./publish sign maps-1 ~/keys/maps.key
```

There can be several maps in one command. The second command can run on another computer than the first one, only the folder has to be copied. **So the computer that builds the maps never needs the key.** Before it asks for the password it says what is new: maps, names, groups, the maker and the address. If something is there that you haven't built or changed, stop.

`sign` notes the number of the list beside the key, in `~/keys/maps.key.last`. With that it notices if a list was made from an old one by mistake. If the note is lost, or you sign on another computer, it says which number to compare yourself.

Now there is:

| | |
| --- | --- |
| `maps-1/server/im-2026010101/` | The map with its manifest, the signature, and `README.md`: a text for people, with the credit for OpenStreetMap |
| `maps-1/server/catalog/` | `catalog.json`, the list of all maps, with its signature and a text |

**The content of `server/` belongs onto the server.** A name like `im-2026010101` never gets another content. Only the files in `catalog/` are replaced with each new list.

`./publish check maps-1` checks everything once more, for example after copying it.

## Uploading

First the maps, and the list at the end. Otherwise somebody could see a map in the list that isn't there yet.

**Your own web server:** any one that offers files with `https`. It should be able to continue an interrupted download (`Accept-Ranges: bytes`), all common ones do that by themselves.

```sh
rsync -a --exclude /catalog/ maps-1/server/ example.org:/var/www/maps/
rsync -a maps-1/server/catalog/ example.org:/var/www/maps/catalog/
```

**GitHub:** each folder is a release, and its name is the tag. The repository needs at least one commit, and must not have "immutable releases" switched on, because the release `catalog` changes. *(These commands weren't tried yet.)*

```sh
cd maps-1/server
for map in *-[0-9]*; do
    gh release create "$map" --repo example/maps --title "$map" --notes-file "$map/README.md" "$map"/*
done
gh release create catalog --repo example/maps --title "List of all maps" --notes-file catalog/README.md catalog/*
```

The next time there are two commands for the list, the second one is for the text of the page:

```sh
gh release upload catalog --repo example/maps --clobber catalog/*
gh release edit catalog --repo example/maps --notes-file catalog/README.md
```

**The list on another server than the maps:** name the address of the maps when you make the folder, for example `--address https://files.example.org/maps`. Then the list says that the map is in `https://files.example.org/maps/im-2026010101/`. All maps of a list have the same address. The next lists keep it, until you name another one. `--address ..` means beside the list again.

**In Navit** the address of the list is `catalog` of `map_manager` in `navit.json`. Navit asks once whether the user trusts the key.

```json
"map_manager": {"catalog": "https://example.org/maps/catalog/catalog.json"}
```

For GitHub it is `https://github.com/example/maps/releases/download/catalog/catalog.json`.

## An update

Load the three files `catalog.json`, `catalog.json.sig` and `catalog.json.pub` from the server into a new folder, or take the ones of the last time. Then only name the maps that are new:

```sh
./build-region im cache/isle-of-man-260101.osm.pbf out --number 2 --water tests/isle-of-man/water-polygons.zip
./publish folder maps-2 --last maps-1/server/catalog/catalog.json out/im/2026010102-download
./publish sign maps-2 ~/keys/maps.key
```

- All other maps stay in the list as they are. Their files stay on the server and aren't in the new folder.
- The number of the list grows by one. Navit refuses a list with a lower number than the last one. So always use the newest list, never an old one or `--first` again. `sign` stops if your key has signed another list with that number already. If you want to make a list again that you have signed but **never uploaded**, use `--not-uploaded`.
- `--remove im` takes a region out of the list. Whoever has the map keeps it. If the region comes back later, for example because the map had a fault, it needs a higher number, also if it is made from the same data: `./build-region ... --number 2`. The list remembers the last one.
- Names and groups come from `regions/regions.json`. They can be corrected without a new map.
- **Delete an old map from the server** some weeks after it was replaced. Somebody could be loading it, or have an older list.

The same maps and the same last list always give the same files, byte by byte.

## What is checked

`publish` stops at the first thing that isn't right:

- Each file has the size and the checksum of its manifest, and unpacks to what the device needs.
- The rules of Navit for a manifest and for the list. A region that Navit would leave out stops it as well.
- Names that a server or Windows would change, more than 1,000 files in a folder, or files of 2,000,000,000 bytes and more.
- Other files than the ones of a map, like a key or notes.
- The credit for OpenStreetMap and the licence, in the manifest, in the tiles and in the texts.
- Your user name, the name of the computer, folders of it, IP and e-mail addresses in the texts, and your folder and `user@computer` in all data. `WAYPACK_PRIVATE` can have more texts, one per line, that must not be in any file.
- Regions without a new map have the same content as in the last list, and that one was signed with your key. So nobody who has changed your server gets your signature for something else.
- The number is the next one, and a build that was published before still has the same content.

## Another key

`publish sign` with a new key needs the old public one once: `--last-key <64 digits>`. All maps in the folder get the new signature. **Name the `-download` folders of all maps,** also of the ones that aren't new, because a map without its folder keeps the old signature. Their large files don't have to be uploaded again, only `manifest.json.sig` and `manifest.json.pub`, and then the list.

What the people see:

- **They have accepted your key in Navit:** Navit asks once more, and says that the maps are from somebody else than before. Tell them the reason and the new key.
- **Your key is one that Navit knows itself** (`Signature::knownKeys()` in its source): nobody is asked, if their Navit knows the new key too. So this order:
  1. A new version of Navit knows both keys.
  2. Wait until nearly everybody has it. Then sign with the new key.
  3. A later version doesn't know the old key any more.

  With a second key from the beginning, that Navit knows although it isn't used, step 2 can come at once if the first one is lost.

**If a key was stolen,** go on in the same order, but don't wait. The old key only stops working in a version of Navit that doesn't know it. There is no way to withdraw a key from a distance.

## Licence

The maps are made from data of OpenStreetMap, so they are under the [Open Database License](https://opendatacommons.org/licenses/odbl/1-0/). Offer them under the same licence, and keep the texts in the folders. On GitHub `README.md` is the text of the release.
