"""Per-tile measures (meta_z18_2x2.json, meta_z16_8x8.json) and Tile2Net confidence masks.

Rebuilt from the Dorchester sample (see README.md, "How the measures were rebuilt"):

- A confidence mask is one 256 x 256 grey PNG per zoom-19 tile. Each pixel is Tile2Net's highest class probability
  (the softmax maximum over sidewalk, road, crosswalk and background) times 255, as uint8. Tile2Net's own dump
  writes floor(255 p); its probability files store round(255 p) per class, whose maximum is round(255 p_max),
  at most 1 above.
- n_uncertain of a zoom-19 tile is the number of its pixels whose confidence is below 128 (p_max < 0.502). A parent
  tile's value is the mean over its children that have imagery. This reproduces every Dorchester record exactly.
- The seven *_area fields are the share of the tile covered by SAM masks of the error typology's categories
  (paper, section V-B). SAM 3 (facebook/sam3) prompted with the field's name ("paved plaza surface", ...), instance
  and mask thresholds 0.5, the union of the instance masks at 256 x 256, rounded to 4 decimals, reproduces the
  sample closely (correlation >= 0.996, median difference < 0.0001; instances near the score threshold can flip).
  Without the SAM 3 weights they are written as null.
"""
from collections import defaultdict

import numpy as np

UNCERTAIN_BELOW = 128
SAM_FIELDS = (
    "paved_plaza_surface_area",
    "isolated_walkway_area",
    "meandering_sidewalk_area",
    "fragmented_sidewalk_area",
    "isolated_roadway_area",
    "vegetated_ground_surface_area",
    "road_marking_surface_area",
)
FIELDS = SAM_FIELDS + ("n_uncertain",)


def confidence(probs):
    """Confidence mask (H, W) uint8 from class probabilities (C, H, W), uint8 (probability x 255) or float (0-1)."""
    probs = np.asarray(probs)
    top = probs.max(axis=0)
    if probs.dtype == np.uint8:
        return top
    return np.floor(np.clip(top, 0, 1) * 255).astype(np.uint8)   # as Tile2Net's prob_mask dump


def n_uncertain(conf):
    """Pixels of a confidence mask below UNCERTAIN_BELOW."""
    return int((np.asarray(conf) < UNCERTAIN_BELOW).sum())


def prompt(field):
    """The SAM 3 text prompt of a field: its name without "_area", e.g. "paved plaza surface"."""
    return field[: -len("_area")].replace("_", " ")


def sam_areas(images, model_dir, device="cuda"):
    """Yield {field: share of the tile covered} for each 256 x 256 RGB image, with SAM 3 (transformers) from
    model_dir. Needs torch, transformers and the SAM 3 weights; run one job at a time on the GPU."""
    import torch
    from transformers import Sam3Model, Sam3Processor
    model = Sam3Model.from_pretrained(model_dir, local_files_only=True).to(device).eval()
    proc = Sam3Processor.from_pretrained(model_dir, local_files_only=True)
    texts = {f: proc(text=[prompt(f)], return_tensors="pt").to(device) for f in SAM_FIELDS}
    for img in images:
        row = {}
        with torch.inference_mode():
            vision = model.get_vision_features(pixel_values=proc(images=[img], return_tensors="pt").to(device).pixel_values)
            for f, t in texts.items():
                out = model(vision_embeds=vision, input_ids=t.input_ids, attention_mask=t.attention_mask)
                masks = proc.post_process_instance_segmentation(out, threshold=0.5, mask_threshold=0.5,
                                                                target_sizes=[img.size[::-1]])[0]["masks"]
                row[f] = round(float(masks.any(0).float().mean()), 4) if len(masks) else 0.0
        yield row


def tile_record(tile_id, conf, areas=None):
    """The zoom-19 record: n_uncertain from the confidence mask; the SAM fields from areas, else None."""
    return {"tile_id": tile_id, **{f: (areas or {}).get(f) for f in SAM_FIELDS}, "n_uncertain": n_uncertain(conf)}


def _key(tile_id):
    x, y = tile_id.split("_")
    return int(x), int(y)


def aggregate(records, k):
    """Parent records for k x k blocks of zoom-19 records (k=2: zoom 18, k=8: zoom 16), sorted by tile number.

    Each field is the mean over the children present; None when no child has a value.
    """
    groups = defaultdict(list)
    for r in records:
        x, y = _key(r["tile_id"])
        groups[(x // k, y // k)].append(r)
    out = []
    for (px, py), kids in sorted(groups.items()):
        rec = {"tile_id": f"{px}_{py}", "k": k, "children_1x1": sorted(r["tile_id"] for r in kids)}
        for f in FIELDS:
            vals = [r[f] for r in kids if r.get(f) is not None]
            rec[f] = float(np.mean(vals)) if vals else None
        out.append(rec)
    return out
