# Preparing a city

`prepare_city.py` turns zoom-19 photo tiles and Tile2Net's outputs into a data folder (`DATA_DIR`) that the server
serves. `compare_city.py` compares a prepared folder with a reference one, for example the Dorchester sample. `build_dorchester.py` builds
the Dorchester sample ([below](#the-dorchester-sample)).

## Inputs

| Option | What |
|---|---|
| `--tiles DIR` | Zoom-19 photo tiles, 256 px, named `<x>/<y>.png` (Tile2Net's input layout, `DIR` is the `19` folder) or `<x>_<y>.jpg`. Tile2Net must have run on these same tiles. |
| `--polygons FILE` | Tile2Net's polygons (GeoJSON or GeoParquet) with `f_type` (`sidewalk`, `road`, `crosswalk`). |
| `--network FILE` | Tile2Net's network (GeoJSON or GeoParquet) with `f_type`. |
| `--probs DIR` | Tile2Net's per-pixel class probabilities: `index.csv` and one `<image>.npz` per stitched image, as written by a Tile2Net run wrapped to keep its softmax (in the sideseeing-network repository: `network/experiments/tile2net_probabilities.py`). |
| `--confidence DIR` | Instead of `--probs`: ready-made confidence masks `<x>_<y>.png`. |
| `--out DIR` | A new folder (refused if it exists and is not empty). |
| `--name`, `--epsg-utm` | The city's name and UTM zone (EPSG code, e.g. 32616 for Chicago, 32619 for Boston). |
| `--center LON LAT`, `--zoom` | The page's start view; default: the extent's centre, zoom 16. |
| `--box W S E N` | Use only the tiles entirely inside this box (degrees). |
| `--exclude FILE` | GeoJSON polygons (each named by `properties.name`) that the tiles' extent must not overlap, e.g. held-out test areas. The run stops with an error, before writing anything, if it does. Repeatable. |
| `--sam3 MODEL_DIR` | SAM 3 weights (Hugging Face `facebook/sam3`, transformers format) for the seven `*_area` measures. Needs `torch` and `transformers`; run on a GPU. Without it those measures are `null`. |

Example (desktop-01, one GPU job at a time):

```bash
flock ~/stewards/gpu.lock python backend/pipeline/prepare_city.py \
    --tiles ~/tiles/19 --polygons run-polygons.parquet --network run-network.parquet --probs probabilities \
    --out ~/stewards/data/mycity --name "My City" --epsg-utm 32616 --exclude held_out.geojson \
    --sam3 ~/models/sam3-offline
```

It needs `numpy`, `Pillow`, `shapely`, `geopandas`, `rasterio`, for the suggestions the model scripts'
dependencies (`generate_suggestions.py` imports `torch` and `segmentation-models-pytorch` through its helpers), and
for `--sam3` also `transformers`.

## Outputs

The folder layout the server reads (see the interface in the issues): `city.json`, `map_tiles/{z}/{x}/{y}.jpg`
(z16 to z19), `tiles/{x}_{y}.jpg`, `masks_tile2net_polygons/`, `masks_confidence/`, `polygons.geojson`,
`network.geojson`, `meta/meta_z18_2x2.json`, `meta/meta_z16_8x8.json`, empty `models/` and `backups/`, plus
`meta/README.json` (how each measure was made) and `READY` (one line of counts, written last).

| Output | How |
|---|---|
| Tiles | Only tiles that have both a photo and Tile2Net probabilities. PNG photos become JPEG (quality 95). |
| `map_tiles` | z19 are the model tiles. z18, z17 and z16 are each made from their z19 children, pasted into one mosaic and reduced with Lanczos, as the authors' `build_pyramid.py` does; missing children are black (the authors skipped such tiles, which hid them from the page). |
| `masks_tile2net_polygons` | Tile2Net's `sidewalk` polygons rasterized per tile with rasterio, as the model scripts rasterize (0 or 255). |
| `masks_confidence` | Tile2Net's top class probability x 255 per pixel (grey PNG). |
| `polygons.geojson` | `generate_suggestions.py`, run with the city's UTM zone, on the polygons clipped to the tiles' extent: Tile2Net's sidewalks per zoom-18 tile (`n_suggestion` 0) and the suggestions (1, 2, ...). When the polygons include roads, `--filter_across_roads` drops suggestions that cross them (paper, section V-D). |
| `network.geojson` | Tile2Net's network clipped to the tiles' extent, with `f_type`. |
| `meta/*.json` | One record per zoom-18 or zoom-16 tile that has imagery: `tile_id`, `k`, `children_1x1`, the measures (mean over the children). |

## Starting lines for lines mode

`prefill_lines.py` adds lines mode's `tasks.geojson` and `lines_prefill.geojson` ([docs/lines.md](../../docs/lines.md))
to a prepared data folder. It needs `numpy`, `shapely` and `pyproj` (and `geopandas` for `--polygons`).

```bash
python backend/pipeline/prefill_lines.py --data ~/stewards/data/mycity --tasks tasks.geojson --roads osm.json \
    --polygons run-polygons.parquet [--drop-outside]
```

| Option | What |
|---|---|
| `--data DIR` | The data folder: `city.json` (for `epsg_utm`), `tiles/`, and `polygons.geojson`, of which only Tile2Net's own polygons (`n_suggestion` 0) are used. |
| `--tasks FILE` | GeoJSON polygons with `id`, `type` (`block` or `corner`) and `street`. Checked against the contract and written to `DIR/tasks.geojson` with only those three properties. A task not entirely inside the folder's tiles stops the run, which lists them; `--drop-outside` drops them instead and counts them. |
| `--roads FILE` | OpenStreetMap street centre lines: GeoJSON lines, or Overpass JSON queried with `out geom`. Lines with a `highway` tag are kept only for streets (`trunk` to `residential`, `unclassified`, `living_street` and the links); service roads, alleys and footways are left out. |
| `--polygons FILE` | Tile2Net's polygons as given to `prepare_city.py` (GeoJSON or GeoParquet, with `f_type`), for the `road` and `crosswalk` polygons: `polygons.geojson` keeps only the sidewalks. Without it, roads and crosswalks are read from `polygons.geojson` when it has them. |

The work is done in the city's UTM zone; the outputs are WGS84.

| Kind | Rule |
|---|---|
| `curb` | Tile2Net's sidewalk polygons are merged (closing the zoom-18 tile seams of `polygons.geojson`) and their boundary is judged every metre. A stretch is street-facing when its outward normal points within 45° of the direction to the nearest street centre line; it is `curb` when it is within 1 m of a Tile2Net road polygon. |
| `parkway` | A street-facing stretch more than 1 m from every road polygon: the strip between is not road. The curb there is left for the person to draw. |
| `back` | A stretch whose outward normal points within 45° of the direction away from the nearest street centre line. |
| `crosswalk` | Tile2Net's crosswalk polygons as they are (outer ring only). |

Stretches that are neither (the ends of a sidewalk, at a crossing) give no line. Consecutive stretches of one kind make
one line. The lines and crosswalks are clipped to each task's outline; where outlines overlap, the piece goes to the
task listed first, so a piece across two tasks is split between them and none is given twice. Each piece is then
simplified to 0.2 m, and pieces shorter than 2 m (lines) or with half a perimeter under 2 m (crosswalks) are dropped.
Each piece gets a `piece` id unique in the file (`p1`, `p2`, ...). The 45°, 1 m, 2 m and 0.2 m are starting values; the
script prints the pieces and length per kind, the tasks without any line and the time taken.

## Bias report

`bias_report.py` reports the controls on bias for lines mode from the data folder and an export (the page's
**Export** button, or `GET /api/lines/export`). It needs only the standard library, plus `shapely` and `pyproj` for
the anchoring comparison.

```bash
python backend/pipeline/bias_report.py --data ~/stewards/data/mycity --export lines_export_2026-12-13.geojson [--json]
```

| Section | Read from | Rule |
|---|---|---|
| Planted errors noticed | `lines_log.jsonl` (submit rows), `lines_prefill.geojson` (each piece's kind) | Only each planted piece's **first** check counts: a later submit follows the "left unchecked" message, so it is prompted. Given by change (`shift 0.5 m`, `shift 1 m`, `shift 2 m`, `shorten 3 m`, `lengthen 3 m`), by kind and by person (the account that submitted). Also the number of submits refused for an unchecked line. |
| Points by origin | The export's lines and crosswalks on prefilled tasks | Share of points `start`, `moved` and `new`, by kind and by person (the task's `by`). A crosswalk's closing point counts like its others. Blind tasks are left out: all their points are `new`. |
| Minutes per 100 m | The export's `timing` and `length_m` | Per task: the minutes of its intervals, and the length of its curb, back and parkway lines. Sums of minutes over sums of metres, blind against prefilled and by person. Tasks without timed minutes are listed and left out. |
| Anchoring | The export's lines, `lines_prefill.geojson`, `city.json` (`epsg_utm`) | Median distance (metres, UTM) from each point of a submitted curb, back or parkway line to Tile2Net's starting line of the same kind in the same task, for blind tasks and for prefilled ones; prefilled minus blind is the pull towards Tile2Net. **Withheld until `reference_frozen.json` is in the data folder**: it scores Tile2Net against the drawing, so it waits until the reference is frozen. |

## The Dorchester sample

The original team's sample city, Dorchester (Boston), is not prepared from Tile2Net's outputs: it is assembled from
their release asset `stewards_files.zip` and the files in `samples/dorchester/`. From the repository root, with
Python 3, `numpy` and `Pillow` (about 560 MB of disk for the folder):

```bash
curl -LO https://github.com/urban-toolkit/sidewalk-stewards/releases/download/v1.0-data/stewards_files.zip
python3 backend/pipeline/build_dorchester.py stewards_files.zip data/dorchester
```

| Output | From |
|---|---|
| `map_tiles/`, `tiles/`, `masks_tile2net_polygons/` | The asset's `map_tiles/tiles/`, `boston/tiles/` and `boston/masks_tile2net_polygons/`, unchanged. |
| `masks_confidence/` | The asset's grey masks `boston/masks_confidence/<x>_<y>.png`; its colour `*_prob_mask.png` files are left out. |
| `models/suggestion_model_00000000T000000Z_placeholder.pt` | The asset's `boston/outputs/suggestion_model.pt`, the placeholder model. |
| `polygons.geojson`, `network.geojson`, `meta/` | `samples/dorchester/`. |
| Missing display tiles | The asset has no z18, z17 or z16 tile where a child is missing (100, 96 and 50 tiles), which hid those places from the page. They are made from their z19 children as `prepare_city.py` makes them, black where a child is missing. |
| `city.json` | Name "Dorchester, Boston", centre (-71.06, 42.3), zoom 13, `epsg_utm` 32619, and the tiles' extent as `bbox`. |
| `backups/`, `READY` | An empty folder; one line of counts, written last. |

The rest of the asset is not used: `boston/masks_groundtruth_polygons/`, `boston/outputs/corrected_*.geojson`, the
old copies of the model scripts, and the authors' pyramid and measure files in `map_tiles/`.

## How the measures were rebuilt

The authors' scripts for the measures and confidence masks are not published. They were rebuilt from the Dorchester
sample (the release asset `stewards_files.zip` and `samples/dorchester/meta/`), the paper (arXiv 2611.20330, section
V-B), Tile2Net's code and the files themselves:

- **Confidence mask**: Tile2Net's `prob_mask`, the softmax maximum over its four classes, written as
  `(p * 255).astype(uint8)` (Tile2Net `tileseg/utils/misc.py`). The sample's values run from 70 to 255, as a maximum
  over four classes should (never below 255/4). From probability files that store `round(255 p)` per class, the
  maximum can be 1 above Tile2Net's value.
- **`n_uncertain`**: pixels of the zoom-19 confidence mask below 128; a parent's value is the mean over its children.
  The release asset also has the authors' older per-tile file (`meta_z19_1x1.json`, with confidence bins), where
  `n_uncertain` is the count of the bins below 50 %; the sample's parent files use the mean of that count.
- **The seven `*_area` measures**: the share of the tile covered by SAM 3 masks for the prompt made from the field's
  name (`paved_plaza_surface_area` -> "paved plaza surface"), score and mask thresholds 0.5, the union of the
  instances at 256 x 256, rounded to 4 decimals per zoom-19 tile; parents take the mean.

The check on Dorchester (`compare_city.py`, results in the pull request) reproduces `n_uncertain` exactly in every
record. The SAM measures match closely: correlation at least 0.996 per measure and median difference below
0.0001; where they differ, a SAM instance near the 0.5 score threshold was kept in one run and not the other
(largest difference 0.068 of a zoom-18 tile).
