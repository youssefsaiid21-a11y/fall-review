"""Rebuild YOLOv8s for the live pilot. Offline build with onnx==1.20.1.

Only changes the shape and corresponding anchor grid. The input and output
hashes must both match before this artifact can be used.
"""

import hashlib
from pathlib import Path

import numpy as np
import onnx
from onnx import numpy_helper as nh

DIR = Path(__file__).resolve().parents[1] / "models"
model = (DIR / "pose.onnx").read_bytes()
assert (
    hashlib.sha256(model).hexdigest()
    == "5c92815cc509a9ccb6a817f4c2816de800092964319ad179a2751eda6df35d83"
)


def constants(w, h):
    axes, strides = [], []
    for s in (8, 16, 32):
        y, x = np.mgrid[: h // s, : w // s]
        axes.append(np.stack((x.ravel(), y.ravel()), axis=0))
        strides.append(np.full(x.size, s))
    g = np.concatenate(axes, axis=1).astype(np.float32)
    st = np.concatenate(strides)[None].astype(np.float32)
    n = g.shape[1]
    return {
        "dfl/Constant": np.array([1, 4, 16, n], np.int64),
        "dfl/Constant_1": np.array([1, 4, n], np.int64),
        "Constant_13": g[None] + 0.5,
        "Constant_14": g[None] + 0.5,
        "Constant_16": st,
        "Constant_23": g,
        "Constant_24": st,
    }


def build(w=384, h=224):
    base, update = constants(640, 640), constants(w, h)
    m = onnx.load_from_string(model)
    g = m.graph
    dims = g.input[0].type.tensor_type.shape.dim
    dims[2].dim_value, dims[3].dim_value = h, w
    g.output[0].type.tensor_type.shape.dim[2].dim_value = update["Constant_23"].shape[1]
    for node in g.node:
        key = node.name.removeprefix("/model.22/")
        if key in update and node.name.startswith("/model.22/"):
            t = node.attribute[0].t
            np.testing.assert_array_equal(nh.to_array(t), base[key])
            t.CopyFrom(nh.from_array(update.pop(key), name=t.name))
    assert not update
    onnx.checker.check_model(m, full_check=True)
    for item in m.metadata_props:
        if item.key == "imgsz":
            item.value = str([h, w])
    out = m.SerializeToString()
    if (
        hashlib.sha256(out).hexdigest()
        != "a9ae78d565cdbe16aab6efbec4a95962de5d2f3916a47f41be89c0f0de9ab3ef"
    ):
        raise ValueError("Unexpected wide export. Verify build dependencies.")
    (DIR / "pose-wide.onnx").write_bytes(out)


if __name__ == "__main__":
    build()
