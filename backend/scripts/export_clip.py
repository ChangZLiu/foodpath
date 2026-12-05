"""Builds the meal-photo model (run once, offline; needs torch + transformers + onnx + onnxruntime, not in production):
  models/clip-image-int8.onnx   CLIP ViT-B/32 image encoder with its projection, int8 (the only part production runs)
  foodpath/data/meals/photo_labels.npy   the label prompts' text embeddings, L2-normalised (foods first, then negatives)
Usage: python scripts/export_clip.py [--labels-only]   (from backend/; --labels-only: only the label embeddings)"""
import json
import sys
from pathlib import Path

import numpy as np
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic
from transformers import CLIPModel, CLIPTokenizer

ROOT = Path(__file__).resolve().parents[1]
NAME = "openai/clip-vit-base-patch32"
spec = json.loads((ROOT / "foodpath/data/meals/photo_labels.json").read_text())
model, tok = CLIPModel.from_pretrained(NAME, attn_implementation="eager").eval(), CLIPTokenizer.from_pretrained(NAME)


class Image(torch.nn.Module):
    def __init__(self, m):
        super().__init__()
        self.m = m

    def forward(self, pixels):
        e = self.m.get_image_features(pixel_values=pixels)
        return e / e.norm(dim=-1, keepdim=True)


if "--labels-only" not in sys.argv:
    out = ROOT / "models"
    out.mkdir(exist_ok=True)
    fp32 = out / "clip-image-fp32.onnx"
    torch.onnx.export(Image(model), torch.zeros(1, 3, 224, 224), str(fp32), input_names=["pixels"], output_names=["embedding"],
                      dynamic_axes={"pixels": {0: "n"}, "embedding": {0: "n"}}, opset_version=17)
    quantize_dynamic(str(fp32), str(out / "clip-image-int8.onnx"), weight_type=QuantType.QUInt8)
    fp32.unlink()

texts = [spec["prompt"].format(l["label"]) for l in spec["labels"]] + [spec["negative_prompt"].format(n) for n in spec["negatives"]]
with torch.no_grad():
    t = model.get_text_features(**tok(texts, padding=True, return_tensors="pt"))
t = (t / t.norm(dim=-1, keepdim=True)).numpy().astype(np.float32)
np.save(ROOT / "foodpath/data/meals/photo_labels.npy", t)
print("labels", t.shape, "logit scale", float(model.logit_scale.exp()))
