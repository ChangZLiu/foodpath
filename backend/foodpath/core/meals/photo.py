"""What foods a meal photo shows, the cheap way: CLIP zero-shot (ViT-B/32 image encoder, int8 ONNX, CPU) scored
against a fixed list of common foods and pantry items (data/meals/photo_labels.json, text embeddings precomputed by
scripts/export_clip.py). It can only name foods on that list, never amounts: the person confirms what it suggests, and
the suggestions go through the same FNDDS linking as typed text. The photo is read in memory and never stored.

One look at the photo's centre names one thing (a box of mac and cheese hid the peas and soup beside it), so the photo
is looked at in several views at once (one batch): the whole of it, large tiles, and small overlapping tiles at two
sizes. A food is suggested when a small view shows it clearly AND a larger view shows it at least a little (a close-up
of burger sauce alone looks like peanut butter); within a view only foods near its best count (the box of pasta next to
the box of mac and cheese), and of lookalikes (hamburger / cheeseburger) only the strongest. Views mostly showing
non-food (a shelf, a recipe card, a person) count for nothing, so a photo of no food suggests nothing."""
from __future__ import annotations

import io
import json
import os
import re
import threading
from functools import lru_cache
from pathlib import Path

import numpy as np

DATA = Path(__file__).resolve().parents[2] / "data" / "meals"
MODEL = Path(os.environ.get("MEAL_PHOTO_MODEL", Path(__file__).resolve().parents[3] / "models" / "clip-image-int8.onnx"))
MAX_BYTES = 300_000                        # the app sends a ~100 KB JPEG (long side 768 px); anything bigger is refused
SCALE = 100.0                              # CLIP's logit scale
LOOK_PX = 768                              # the photo is looked at no larger than this
LARGE, SMALL = (0.6,), (0.35, 0.45)        # tile sides, as a share of the photo's shorter side; tiles overlap by half
MIN_FOOD_SHARE = 0.4                       # a view counts when food labels hold at least this much of it
NEAR_BEST = 0.5                            # within a view, foods with at least half the best food's weight
MIN_SMALL, MIN_LARGE = 0.3, 0.1            # a food: this clear in some view, and at least this in a whole/large view
MAX_FOODS, BATCH = 5, 32
LOOKALIKE = [{"hamburger", "cheeseburger"}, {"pasta", "macaroni and cheese", "noodles", "spaghetti with tomato sauce", "lasagna"},
             {"pancakes", "waffles", "french toast", "tortilla", "quesadilla", "burrito", "taco"}, {"eggs", "omelet"},
             {"soup", "cream of mushroom soup", "chicken noodle soup", "tomato soup", "ramen"}]
MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
_lock = threading.Lock()


class PhotoUnavailable(RuntimeError):
    """The model file or its runtime is not installed (tests, a local run without models/)."""


class NotAnImage(ValueError):
    pass


@lru_cache(maxsize=1)
def _labels():
    spec = json.loads((DATA / "photo_labels.json").read_text())
    emb = np.load(DATA / "photo_labels.npy")
    assert emb.shape[0] == len(spec["labels"]) + len(spec["negatives"])
    return spec, emb


@lru_cache(maxsize=1)
def _session():
    try:
        import onnxruntime as ort
    except ImportError as e:
        raise PhotoUnavailable("onnxruntime is not installed") from e
    if not MODEL.exists():
        raise PhotoUnavailable(f"no model at {MODEL}")
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 2
    return ort.InferenceSession(str(MODEL), opts, providers=["CPUExecutionProvider"])


def available() -> bool:
    try:
        _session()
        return True
    except PhotoUnavailable:
        return False


def _norm(img) -> np.ndarray:
    from PIL import Image
    a = np.asarray(img.resize((224, 224), Image.BICUBIC), np.float32) / 255.0
    return ((a - MEAN) / STD).transpose(2, 0, 1)


def _tiles(img, frac: float) -> list:
    w, h = img.size
    t = max(32, int(min(w, h) * frac))
    step = max(1, t // 2)
    xs = sorted({*range(0, w - t + 1, step), w - t})
    ys = sorted({*range(0, h - t + 1, step), h - t})
    return [img.crop((x, y, x + t, y + t)) for y in ys for x in xs]


def open_image(data: bytes):
    from PIL import Image, ImageOps, UnidentifiedImageError
    if not data or len(data) > MAX_BYTES:
        raise NotAnImage("The photo is empty or too large.")
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except (UnidentifiedImageError, OSError) as e:
        raise NotAnImage("That file isn't a photo we can read.") from e
    img.thumbnail((LOOK_PX, LOOK_PX))
    return img


def views(img) -> tuple[np.ndarray, int]:
    """[n, 3, 224, 224] and how many come first as the whole / large views: the photo padded to a square, its centre
    square, the large tiles; then the small tiles."""
    from PIL import Image
    w, h = img.size
    side, s = max(w, h), min(w, h)
    pad = Image.new("RGB", (side, side), (124, 116, 104))
    pad.paste(img, ((side - w) // 2, (side - h) // 2))
    centre = img.crop(((w - s) // 2, (h - s) // 2, (w - s) // 2 + s, (h - s) // 2 + s))
    large = [pad, centre] + [t for f in LARGE for t in _tiles(img, f)]
    small = [t for f in SMALL for t in _tiles(img, f)]
    return np.stack([_norm(v) for v in large + small]).astype(np.float32), len(large)


@lru_cache(maxsize=1)
def _families():
    """Labels of one food ("peas", "a can of peas") share a family: their weights add up within a view."""
    spec, _ = _labels()
    fam = [re.sub(r"^canned ", "", label["mention"]) for label in spec["labels"]]
    names = sorted(set(fam))
    m = np.zeros((len(fam), len(names)), np.float32)
    for i, f in enumerate(fam):
        m[i, names.index(f)] = 1
    return names, m


def suggest(embeddings: np.ndarray, n_large: int) -> list[dict]:
    """The foods to suggest from the views' embeddings (the first n_large are the whole / large views), best first."""
    spec, emb = _labels()
    n = len(spec["labels"])
    names, fam = _families()
    logits = SCALE * (embeddings @ emb.T)
    p = np.exp(logits - logits.max(1, keepdims=True))
    p /= p.sum(1, keepdims=True)
    food = p[:, :n] * (p[:, :n].sum(1, keepdims=True) >= MIN_FOOD_SHARE)      # views of mostly non-food count for nothing
    q = food @ fam
    q = q * (q >= NEAR_BEST * q.max(1, keepdims=True))                        # only foods near each view's best
    best, large = q.max(0), q[:n_large].max(0)
    out, groups = [], set()
    for j in np.argsort(-best):
        if best[j] < MIN_SMALL or len(out) >= MAX_FOODS:
            break
        if large[j] < MIN_LARGE:
            continue
        g = next((k for k, grp in enumerate(LOOKALIKE) if names[j] in grp), None)
        if g is not None and g in groups:
            continue
        groups.add(g)
        members = np.flatnonzero(fam[:, j])
        i = int(members[np.argmax(food[:, members].max(0))])                  # the family's clearest label ("a can of peas")
        out.append({"label": spec["labels"][i]["label"], "mention": spec["labels"][i]["mention"], "score": round(float(best[j]), 3)})
    return out


def identify(data: bytes) -> list[dict]:
    x, n_large = views(open_image(data))
    sess = _session()
    with _lock:                                          # one photo at a time per process (2 threads each)
        e = np.concatenate([sess.run(["embedding"], {"pixels": x[i:i + BATCH]})[0] for i in range(0, len(x), BATCH)])
    return suggest(e, n_large)
