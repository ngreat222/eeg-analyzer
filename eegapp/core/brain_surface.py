"""Bundled MRI-derived ICBM152 anatomical background, registered to head space."""
from functools import lru_cache

import numpy as np

from ..compat import resource_path


@lru_cache(maxsize=1)
def load_brain_surface():
    """Return read-only vertices (MNE head x-right, y-forward, z-up in mm) and triangular faces."""
    with np.load(resource_path("assets", "brain", "icbm152_cortex.npz"), allow_pickle=False) as mesh:
        vertices, faces = mesh["vertices"], mesh["faces"]
    vertices.setflags(write=False)
    faces.setflags(write=False)
    return vertices, faces


@lru_cache(maxsize=1)
def _standard_sensors_mm():
    import mne

    # MNE renamed standard_1020 to colin27_1020 in 1.12.
    key = "colin27_1020" if "colin27_1020" in mne.channels.get_builtin_montages() else "standard_1020"
    montage = mne.channels.make_standard_montage(key)
    head = mne.channels.transform_to_head(montage)
    return {name.casefold(): np.asarray(xyz) * 1000 for name, xyz in head.get_positions()["ch_pos"].items()}


def _alignment(names, positions_mm):
    """Proper similarity using broad coverage of reference scalp sensors; no EEG is transformed."""
    identity = tuple(np.eye(4).ravel())
    fallback = "采用标准模板位姿"
    known = _standard_sensors_mm()
    source, target = [], []
    for name, xyz in zip(names, positions_mm):
        key = str(name).casefold()
        if key in known and np.isfinite(xyz).all() and np.any(xyz):
            source.append(known[key])
            target.append(xyz)
    if len(source) < 4:
        return identity, "同名定位电极不足 4 个，" + fallback
    source, target = np.asarray(source), np.asarray(target)
    center, target_center = source.mean(axis=0), target.mean(axis=0)
    x, y = source - center, target - target_center
    s = np.linalg.svd(x, compute_uv=False)
    if (s[-1] < .08 * s[0] or (source[:, :2].min(axis=0) > -15).any()
            or (source[:, :2].max(axis=0) < 15).any()):
        return identity, "同名电极空间覆盖不足，" + fallback
    u, singular, vt = np.linalg.svd(x.T @ y)
    rotation = vt.T @ u.T
    scale = singular.sum() / np.sum(x**2)
    if np.linalg.det(rotation) < 0 or not .65 <= scale <= 1.4:
        return identity, "电极朝向或尺度与模板不匹配，" + fallback
    residual = np.linalg.norm(scale * x @ rotation.T - y, axis=1)
    rms = float(np.sqrt(np.mean(residual**2)))
    if rms > 15 * scale or residual.max() > 32 * scale:
        return identity, "电极与模板的拟合误差过大，" + fallback
    transform = np.eye(4)
    transform[:3, :3] = scale * rotation
    transform[:3, 3] = target_center - scale * rotation @ center
    return tuple(np.round(transform.ravel(), 9)), f"{len(x)} 个同名电极近似配准，均方根误差 {rms:.1f} mm"


@lru_cache(maxsize=12)
def _aligned_mesh(key):
    transform = np.asarray(key).reshape(4, 4)
    vertices, faces = load_brain_surface()
    result = (vertices @ transform[:3, :3].T + transform[:3, 3]).astype(np.float32)
    result.setflags(write=False)
    return result, faces


def brain_for_sensors(names, positions_mm):
    """Fit the anatomical context to named sensors, preserving measured coordinates."""
    key, note = _alignment(names, np.asarray(positions_mm, dtype=float))
    return *_aligned_mesh(key), note


def brain_face_colors(vertices, faces):
    """Muted gray-blue anatomical shading from outward surface normals (RGB floats)."""
    a, b, c = vertices[faces].transpose(1, 0, 2)
    face_normals = np.cross(b - a, c - a)
    normals = np.zeros_like(vertices)
    for corner in faces.T:
        np.add.at(normals, corner, face_normals)
    normals /= np.maximum(np.linalg.norm(normals, axis=1, keepdims=True), 1e-12)
    # Recessed folds receive less light. This uses mesh geometry only, never EEG.
    start, end = faces.ravel(), np.roll(faces, -1, axis=1).ravel()
    direction = vertices[end] - vertices[start]
    direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-12)
    bending = np.einsum("ij,ij->i", direction, normals[start])
    degree = np.bincount(start, minlength=len(vertices))
    concavity = np.bincount(start, weights=bending, minlength=len(vertices)) / np.maximum(degree, 1)
    light = .65 * normals[:, 2] + .23 * normals[:, 1] + .19 * np.abs(normals[:, 0])
    vertex_shade = .68 + .27 * light - .25 * np.clip(4 * concavity, 0, 1)
    shade = np.clip(vertex_shade[faces].mean(axis=1), .31, .99)
    return shade[:, None] * np.array([.92, .94, .96], dtype=np.float32)


# In each orthographic view these are horizontal, vertical and toward-viewer axes.
_X, _Y, _Z = np.eye(3)
BRAIN_VIEWS = {"左侧": (_Y, _Z, -_X), "右侧": (-_Y, _Z, _X),
               "前方": (-_X, _Z, _Y), "后方": (_X, _Z, -_Y), "俯视": (_X, _Y, _Z)}


@lru_cache(maxsize=10)
def _projection_images(key):
    # Cache the static anatomy across all conditions. EEG markers/edges remain
    # independent vector artists when the user saves an SVG or PDF.
    from PIL import Image, ImageDraw

    vertices, faces = _aligned_mesh(key)
    face_colors = np.rint(255 * brain_face_colors(vertices, faces)).astype(np.uint8)
    outputs = {}
    for view, axes in BRAIN_VIEWS.items():
        projected = vertices @ np.array(axes).T
        xy = projected[:, :2]
        lo, hi = xy.min(axis=0) - .5, xy.max(axis=0) + .5
        extent = (lo[0], hi[0], lo[1], hi[1])
        px_per_mm = 720 / (hi - lo).max()
        width, height = np.ceil((hi - lo) * px_per_mm).astype(int)
        pixels = (xy - lo) / (hi - lo) * [width - 1, height - 1]
        pixels[:, 1] = height - 1 - pixels[:, 1]
        pixels = pixels.round().astype(int)
        image = Image.new("RGBA", (width, height))
        draw = ImageDraw.Draw(image)
        depth = projected[faces, 2].mean(axis=1)
        for index in np.argsort(depth):
            draw.polygon(pixels[faces[index]].ravel().tolist(), fill=tuple(face_colors[index]))
        image.thumbnail((410, 410), Image.Resampling.LANCZOS)
        outputs[view] = (np.asarray(image), extent)
    return outputs


def brain_projections_for_sensors(names, positions_mm):
    """Return orthographic anatomical rasters and their exact extents in head mm."""
    key, note = _alignment(names, np.asarray(positions_mm, dtype=float))
    return _projection_images(key), note
