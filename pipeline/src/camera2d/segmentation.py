"""Step 2: segment floor / walls / fixtures on clean background images with SAM 3 (text prompts).

Each class is the union of the instances SAM 3 finds for its prompts. The `person` class is only a
check that data_prep removed everyone: it should come back (almost) empty.

Outputs per image, in --out:
  <name>_seg.npz      bool masks per class (+ contact edges) and per-instance scores
  <name>_overlay.png  colour overlay + legend, for checking by eye
  summary.json        per image/class: #instances, best score, % of image covered

Usage (GPU; sam3 needs access to the gated checkpoint facebook/sam3 and an HF token):
    python -m camera2d.segmentation data/raw/Warehouse_008/*_bg.png --out data/output/seg_008
    python -m camera2d.segmentation data/raw/*/*_bg.png --backend gsam2 --threshold 0.3 --out data/output/seg_gsam2
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

import cv2
import numpy as np

# C2D_SAM3 = a local folder with the checkpoint (e.g. cached on Drive): no HF token needed then
MODEL_ID = os.environ.get("C2D_SAM3", "facebook/sam3")

# class -> text prompts (instances of all prompts are merged into the class mask)
CLASSES: dict[str, list[str]] = {
    "floor": ["floor"],
    "wall": ["wall"],
    "shelf": ["shelf", "pallet rack", "metal shelving"],
    "cabinet": ["cabinet", "counter"],
    # stacked goods standing on the floor (often against walls): not shelves, but just as blocking
    "goods": ["cardboard box", "wooden crate", "pallet"],
    # tables, desks and parked carts: free-standing objects on the floor, no racks (open-plan stores)
    "furniture": ["table", "desk", "shopping cart"],
    "door": ["door"],
    "person": ["person"],  # check only: should be empty on clean backgrounds
}
STUFF = ("floor", "wall")  # large regions: no size / floor-overlap filtering
OBSTACLE = ("shelf", "cabinet", "goods", "furniture")  # merged into "obstacle": the map only needs "something stands here"
COLORS = {  # BGR
    "floor": (80, 200, 80), "wall": (200, 120, 40), "shelf": (40, 140, 255),
    "cabinet": (200, 60, 200), "goods": (30, 105, 160), "furniture": (180, 200, 60), "door": (60, 220, 230),
    "person": (0, 0, 255),
}


class Sam3Segmenter:
    def __init__(self, model_id: str = MODEL_ID, device: str | None = None, fp16: bool = False):
        import torch
        from transformers import Sam3Model, Sam3Processor

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        dtype = torch.float16 if fp16 and self.device == "cuda" else torch.float32
        self.model = Sam3Model.from_pretrained(model_id, dtype=dtype).to(self.device).eval()
        self.processor = Sam3Processor.from_pretrained(model_id)
        self.dtype = dtype

    def _post(self, outputs, sizes, threshold, mask_threshold):
        return self.processor.post_process_instance_segmentation(
            outputs, threshold=threshold, mask_threshold=mask_threshold, target_sizes=sizes)[0]

    def segment(self, image_bgr: np.ndarray, prompts: list[str],
                threshold: float = 0.4, mask_threshold: float = 0.5) -> dict[str, dict]:
        """prompt -> {"masks": (N,H,W) bool, "scores": (N,), "boxes": (N,4)}"""
        from PIL import Image

        torch = self.torch
        image = Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
        img_inputs = self.processor(images=image, return_tensors="pt").to(self.device)
        sizes = img_inputs.get("original_sizes").tolist()
        pixel_values = img_inputs.pixel_values.to(self.dtype)
        with torch.no_grad():
            try:  # compute image features once, reuse for every prompt
                vision = self.model.get_vision_features(pixel_values=pixel_values)
            except Exception:
                vision = None
        out = {}
        for prompt in prompts:
            with torch.no_grad():
                if vision is not None:
                    text_inputs = self.processor(text=prompt, return_tensors="pt").to(self.device)
                    outputs = self.model(vision_embeds=vision, **text_inputs)
                else:
                    inputs = self.processor(images=image, text=prompt, return_tensors="pt").to(self.device)
                    inputs["pixel_values"] = inputs["pixel_values"].to(self.dtype)
                    outputs = self.model(**inputs)
            r = self._post(outputs, sizes, threshold, mask_threshold)
            out[prompt] = {k: _np(r[k]) for k in ("masks", "scores", "boxes")}
            out[prompt]["masks"] = out[prompt]["masks"].astype(bool).reshape(-1, *image_bgr.shape[:2])
        return out


class GroundedSam2Segmenter:
    """Fallback without gated weights: Grounding DINO finds boxes for each text prompt,
    SAM 2.1 turns every box into a mask. Same output format as Sam3Segmenter.segment."""

    def __init__(self, det_id: str = "IDEA-Research/grounding-dino-base",
                 sam_id: str = "facebook/sam2.1-hiera-large", device: str | None = None):
        import torch
        from transformers import (AutoModelForZeroShotObjectDetection, AutoProcessor,
                                  Sam2Model, Sam2Processor)

        self.torch = torch
        self.device = device or ("cuda" if torch.cuda.is_available() else "cpu")
        self.det_proc = AutoProcessor.from_pretrained(det_id)
        self.det = AutoModelForZeroShotObjectDetection.from_pretrained(det_id).to(self.device).eval()
        self.sam_proc = Sam2Processor.from_pretrained(sam_id)
        self.sam = Sam2Model.from_pretrained(sam_id).to(self.device).eval()

    def detect(self, image, prompt: str, threshold: float, text_threshold: float = 0.25):
        torch = self.torch
        text = prompt.lower().strip().rstrip(".") + "."
        inputs = self.det_proc(images=image, text=text, return_tensors="pt").to(self.device)
        with torch.no_grad():
            outputs = self.det(**inputs)
        r = self.det_proc.post_process_grounded_object_detection(
            outputs, inputs.input_ids, threshold=threshold, text_threshold=text_threshold,
            target_sizes=[image.size[::-1]])[0]
        return _np(r["boxes"]).reshape(-1, 4), _np(r["scores"]).reshape(-1)

    def masks_from_boxes(self, image, boxes: np.ndarray) -> np.ndarray:
        torch = self.torch
        w, h = image.size
        if len(boxes) == 0:
            return np.zeros((0, h, w), bool)
        inputs = self.sam_proc(images=image, input_boxes=[boxes.tolist()], return_tensors="pt").to(self.device)
        with torch.no_grad():
            outputs = self.sam(**inputs, multimask_output=False)
        m = self.sam_proc.post_process_masks(outputs.pred_masks.cpu(), inputs["original_sizes"])[0]
        return _np(m).reshape(len(boxes), -1, h, w)[:, 0] > 0.5

    def segment(self, image_bgr: np.ndarray, prompts: list[str],
                threshold: float = 0.3, mask_threshold: float = 0.5) -> dict[str, dict]:
        from PIL import Image

        image = Image.fromarray(cv2.cvtColor(image_bgr, cv2.COLOR_BGR2RGB))
        out = {}
        for prompt in prompts:
            boxes, scores = self.detect(image, prompt, threshold)
            out[prompt] = {"masks": self.masks_from_boxes(image, boxes), "scores": scores, "boxes": boxes}
        return out


BACKENDS = {"sam3": Sam3Segmenter, "gsam2": GroundedSam2Segmenter}


def _np(x) -> np.ndarray:
    return x.detach().float().cpu().numpy() if hasattr(x, "detach") else np.asarray(x)


def filter_instances(per_prompt: dict[str, dict], shape: tuple[int, int],
                     classes: dict[str, list[str]] = CLASSES, max_box_frac: float = 1.0,
                     max_floor_overlap: float = 0.7) -> tuple[dict[str, dict], dict[str, int]]:
    """Drop object instances (not floor/wall) whose mask lies mostly (> max_floor_overlap) on the floor:
    the detector grabbed the floor. Optional: also drop boxes covering > max_box_frac of the image
    (off by default: run 2 showed it removes real racks that stand close to the camera).
    Returns (filtered per_prompt, dropped count per prompt)."""
    h, w = shape
    floor = np.zeros(shape, bool)
    for p in classes.get("floor", []):
        r = per_prompt.get(p)
        if r is not None and len(r["masks"]):
            floor |= r["masks"].any(0)
    stuff_prompts = {p for c in STUFF for p in classes.get(c, [])}
    out, dropped = {}, {}
    for p, r in per_prompt.items():
        if p in stuff_prompts or not len(r["masks"]):
            out[p] = r
            continue
        keep = []
        for i, m in enumerate(r["masks"]):
            x1, y1, x2, y2 = r["boxes"][i]
            box_frac = max(0.0, x2 - x1) * max(0.0, y2 - y1) / (h * w)
            area = m.sum()
            on_floor = (m & floor).sum() / area if area else 1.0
            keep.append(box_frac <= max_box_frac and on_floor <= max_floor_overlap)
        keep = np.array(keep, bool)
        out[p] = {k: np.asarray(v)[keep] for k, v in r.items()}
        dropped[p] = int((~keep).sum())
    return out, dropped


def fill_hull(mask: np.ndarray) -> np.ndarray:
    """Convex hull of a mask, filled. SAM often cuts only the thin metal frame of a rack; the map needs
    the solid block (frame + goods) so its floor-contact edge runs along the whole footprint."""
    pts = cv2.findNonZero(mask.astype(np.uint8))
    if pts is None:
        return mask
    out = np.zeros(mask.shape, np.uint8)
    cv2.fillConvexPoly(out, cv2.convexHull(pts), 1)
    return out.astype(bool)


def fill_instances(per_prompt: dict[str, dict], classes: dict[str, list[str]] = CLASSES,
                   fill: tuple[str, ...] = ("shelf", "cabinet")) -> dict[str, dict]:
    """Replace each instance mask of the `fill` classes by its filled convex hull. Not "goods": boxes are
    already solid, and a row of goods along two walls is L-shaped, so its hull would cover the wall between."""
    prompts = {p for c in fill for p in classes.get(c, [])}
    out = {}
    for p, r in per_prompt.items():
        if p in prompts and len(r["masks"]):
            r = dict(r, masks=np.stack([fill_hull(m) for m in r["masks"]]))
        out[p] = r
    return out


def merge_classes(per_prompt: dict[str, dict], shape: tuple[int, int],
                  classes: dict[str, list[str]] = CLASSES) -> dict[str, dict]:
    """class -> {"mask": (H,W) bool, "scores": list[float]}"""
    res = {}
    for cls, prompts in classes.items():
        m = np.zeros(shape, bool)
        scores: list[float] = []
        for p in prompts:
            r = per_prompt.get(p)
            if r is not None and len(r["masks"]):
                m |= r["masks"].any(0)
                scores += [float(s) for s in r["scores"]]
        res[cls] = {"mask": m, "scores": scores}
    return res


def resolve_overlaps(cls_masks: dict[str, np.ndarray]) -> dict[str, np.ndarray]:
    """Fixtures win over floor/wall where masks overlap (a shelf standing on the floor is not floor)."""
    out = {k: v.copy() for k, v in cls_masks.items()}
    things = np.zeros_like(next(iter(out.values())))
    for k in (*OBSTACLE, "door", "person"):
        if k in out:
            things |= out[k]
    for k in ("floor", "wall"):
        if k in out:
            out[k] &= ~things
    return out


def contact_edges(obj_mask: np.ndarray, floor_mask: np.ndarray, reach: int = 6) -> np.ndarray:
    """Bottom edge of an object where it touches the floor: object pixels with floor within `reach`
    px straight below. Vertical side edges (floor beside, not below) are dropped by construction."""
    h = obj_mask.shape[0]
    floor_below = np.zeros_like(floor_mask)
    for d in range(1, reach + 1):
        floor_below[:h - d] |= floor_mask[d:]
    bottom = obj_mask.copy()
    bottom[:-1] &= ~obj_mask[1:]  # lowest pixel of each vertical run
    return bottom & floor_below


def wall_contact_edges(wall_mask: np.ndarray, floor_mask: np.ndarray, blockers: np.ndarray | None = None,
                       reach: int | None = None) -> np.ndarray:
    """Where the floor ends against a wall, seen from the floor side: top-edge pixels of the floor mask whose
    first labelled pixel above (within `reach` px) is wall, not an obstacle (`blockers`).
    contact_edges() starts from the wall's lowest pixel instead and fails on real masks: the wall mask often
    bleeds down over the floor (its lowest pixel is then inside the floor or at the image border) or stops
    short of it. The floor's own edge lies on the floor plane either way.
    reach (default 8 % of the image height, ~86 px at 1080p): real masks leave an unlabelled band of 30-90 px
    between floor and wall (skirting, the wall's lower part); much larger gaps are mostly goods standing in
    front of the wall, whose floor edge is not where the wall is."""
    h = floor_mask.shape[0]
    reach = int(round(0.08 * h)) if reach is None else reach
    edge = floor_mask.copy()
    edge[0] = False                                   # floor cut by the image border: no information
    edge[1:] &= ~floor_mask[:-1]                      # floor pixel with non-floor directly above
    blockers = np.zeros_like(floor_mask) if blockers is None else blockers
    out = np.zeros_like(floor_mask)
    undecided = edge.copy()
    for d in range(1, reach + 1):
        above_w = np.zeros_like(floor_mask)
        above_b = np.zeros_like(floor_mask)
        above_w[d:] = wall_mask[:h - d]
        above_b[d:] = blockers[:h - d]
        out |= undecided & above_w & ~above_b
        undecided &= ~(above_w | above_b)
    return out


def overlay(image_bgr: np.ndarray, cls_masks: dict[str, np.ndarray],
            edges: dict[str, np.ndarray] | None = None, alpha: float = 0.45) -> np.ndarray:
    vis = image_bgr.copy()
    for cls, m in cls_masks.items():
        if m.any():
            col = np.array(COLORS.get(cls, (255, 255, 255)), np.uint8)
            vis[m] = (vis[m] * (1 - alpha) + col * alpha).astype(np.uint8)
            cnts, _ = cv2.findContours(m.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            cv2.drawContours(vis, cnts, -1, tuple(int(c) for c in col), 2)
    for e in (edges or {}).values():
        vis[cv2.dilate(e.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0] = (255, 255, 255)
    for i, cls in enumerate(cls_masks):  # legend
        y = 30 + 32 * i
        cv2.rectangle(vis, (10, y - 20), (34, y + 4), COLORS.get(cls, (255, 255, 255)), -1)
        cv2.putText(vis, f"{cls} {cls_masks[cls].mean():.0%}", (42, y), cv2.FONT_HERSHEY_SIMPLEX,
                    0.8, (255, 255, 255), 2, cv2.LINE_AA)
    return vis


def run(images: list[Path], out_dir: Path, threshold: float, fp16: bool, backend: str = "sam3",
        fill: bool = True) -> dict:
    seg = Sam3Segmenter(fp16=fp16) if backend == "sam3" else BACKENDS[backend]()
    print(f"backend: {backend}")
    prompts = [p for ps in CLASSES.values() for p in ps]
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for path in images:
        img = cv2.imread(str(path))
        if img is None:
            print(f"skip unreadable {path}")
            continue
        raw = seg.segment(img, prompts, threshold=threshold)
        kept, dropped = filter_instances(raw, img.shape[:2])
        if fill:
            kept = fill_instances(kept)
        merged = merge_classes(kept, img.shape[:2])
        masks = resolve_overlaps({k: v["mask"] for k, v in merged.items()})
        shown = dict(masks)  # overlay shows the detailed classes
        masks["obstacle"] = np.logical_or.reduce([masks[k] for k in OBSTACLE])
        edges = {"obstacle_contact": contact_edges(masks["obstacle"], masks["floor"]),
                 "wall_contact": wall_contact_edges(masks["wall"], masks["floor"], masks["obstacle"])}
        name = f"{path.parent.name}_{path.stem}"  # scenes reuse camera names
        np.savez_compressed(out_dir / f"{name}_seg.npz", **masks, **edges,
                            **{f"{k}_scores": np.array(v["scores"]) for k, v in merged.items()})
        cv2.imwrite(str(out_dir / f"{name}_overlay.png"), overlay(img, shown, edges))
        summary[name] = {k: {"instances": len(merged[k]["scores"]),
                             "best_score": round(max(merged[k]["scores"], default=0.0), 3),
                             "coverage": round(float(masks[k].mean()), 4)} for k in merged}
        summary[name]["obstacle"] = {"instances": sum(summary[name][k]["instances"] for k in OBSTACLE),
                                     "best_score": 0.0, "coverage": round(float(masks["obstacle"].mean()), 4)}
        summary[name]["dropped"] = {p: n for p, n in dropped.items() if n}
        line = "  ".join(f"{k}:{v['instances']}/{v['coverage']:.0%}" for k, v in summary[name].items()
                         if k != "dropped")
        print(f"{name}: {line}  dropped:{summary[name]['dropped'] or '-'}")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("images", type=Path, nargs="+")
    p.add_argument("--out", type=Path, default=Path("data/output/seg"))
    p.add_argument("--backend", choices=sorted(BACKENDS), default="sam3",
                   help="sam3 (gated facebook/sam3) or gsam2 (Grounding DINO + SAM 2.1, no token needed)")
    p.add_argument("--threshold", type=float, default=0.4, help="instance / box score threshold")
    p.add_argument("--fp16", action="store_true", help="half precision on GPU (less memory)")
    p.add_argument("--no-fill", action="store_true", help="keep raw obstacle masks (no convex-hull fill)")
    args = p.parse_args()
    run(args.images, args.out, args.threshold, args.fp16, args.backend, fill=not args.no_fill)


if __name__ == "__main__":
    main()
