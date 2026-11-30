"""Depth-test electrode markers and connections against a rotating cortical surface."""
from itertools import chain

import numpy as np
from matplotlib.artist import Artist, allow_rasterization
from matplotlib.backends.backend_agg import RendererAgg
from matplotlib.collections import LineCollection, PathCollection
from matplotlib.colors import to_rgba_array
from matplotlib.markers import MarkerStyle
from matplotlib.transforms import Affine2D, IdentityTransform
from scipy.spatial import cKDTree


def _project(points, camera):
    points = np.asarray(points, dtype=float)
    homogeneous = points @ camera[:, :3].T + camera[:, 3]
    return homogeneous[..., :3] / homogeneous[..., 3:]


def _behind_surface(triangles, samples):
    """For each camera ray, is any surface triangle nearer than the sampled mark?"""
    hidden = np.zeros(len(samples), dtype=bool)
    if not len(samples) or not len(triangles):
        return hidden
    base = triangles[:, 0]
    first = triangles[:, 1] - base
    second = triangles[:, 2] - base
    det = first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]
    useful = np.abs(det) > 1e-15
    base, first, second, det = base[useful], first[useful], second[useful], det[useful]
    xy = triangles[useful, :, :2]
    center = xy.mean(axis=1)
    radius = np.linalg.norm(xy - center[:, None], axis=2).max(axis=1)
    near = cKDTree(samples[:, :2]).query_ball_point(center, radius + 1e-12, return_sorted=False)
    lengths = np.fromiter(map(len, near), dtype=np.intp, count=len(near))
    sample_ids = np.fromiter(chain.from_iterable(near), dtype=np.intp, count=int(lengths.sum()))
    face_ids = np.repeat(np.arange(len(base)), lengths)
    delta = samples[sample_ids, :2] - base[face_ids, :2]
    ab, ac = first[face_ids], second[face_ids]
    u = (delta[:, 0] * ac[:, 1] - delta[:, 1] * ac[:, 0]) / det[face_ids]
    v = (ab[:, 0] * delta[:, 1] - ab[:, 1] * delta[:, 0]) / det[face_ids]
    depth = base[face_ids, 2] + u * ab[:, 2] + v * ac[:, 2]
    hits = (u >= -1e-9) & (v >= -1e-9) & (u + v <= 1 + 1e-9) & (depth < samples[sample_ids, 2] - 1e-9)
    hidden[sample_ids[hits]] = True
    return hidden


def _split_network(segments, counts, nodes, triangles):
    """Chunk dense graphs without dropping edges or reducing the depth-test resolution."""
    indices = np.arange(len(segments))
    if not len(segments):
        return segments, indices, np.empty(0, dtype=bool), _behind_surface(triangles, nodes)
    boundaries = np.flatnonzero(np.diff(np.cumsum(counts) // 32768)) + 1
    pieces, sources, hidden_pieces = [], [], []
    delta = segments[:, 1] - segments[:, 0]
    for batch_number, batch in enumerate(np.split(indices, boundaries)):
        steps = counts[batch]
        edge_ids = np.repeat(batch, steps)
        start_t = (np.arange(len(edge_ids)) - np.repeat(np.cumsum(steps) - steps, steps)) / counts[edge_ids]
        half_step = .5 / counts[edge_ids]
        samples = segments[edge_ids, 0] + (start_t + half_step)[:, None] * delta[edge_ids]
        if batch_number == 0:
            hidden = _behind_surface(triangles, np.vstack((samples, nodes)))
            flags, rear_nodes = hidden[:len(samples)], hidden[len(samples):]
        else:
            flags = _behind_surface(triangles, samples)
        starts = np.r_[0, np.flatnonzero((np.diff(edge_ids) != 0) | (flags[1:] != flags[:-1])) + 1]
        ends = np.r_[starts[1:], len(samples)] - 1
        source = edge_ids[starts]
        bounds = np.stack((start_t[starts], start_t[ends] + 2 * half_step[ends]), axis=1)
        pieces.append(segments[source, :1] + bounds[:, :, None] * delta[source, None])
        sources.append(source)
        hidden_pieces.append(flags[starts])
    return np.concatenate(pieces), np.concatenate(sources), np.concatenate(hidden_pieces), rear_nodes


class _NetworkLayer(Artist):
    def __init__(self, scene, zorder):
        super().__init__()
        self.scene = scene
        ax = scene.axes
        self.set_zorder(zorder)
        self.lines = LineCollection([], transform=ax.transData, capstyle="butt")
        marker = MarkerStyle("o")
        circle = marker.get_path().transformed(marker.get_transform())
        self.nodes = PathCollection([circle], sizes=[36], offset_transform=ax.transData,
                                    edgecolors="#34495c", linewidths=.7)
        self.nodes.set_transform(IdentityTransform())
        for child in (self.lines, self.nodes):
            child.set_figure(ax.get_figure())
            child.axes = ax
            child.set_clip_path(ax.patch)
        ax.add_artist(self)

    def draw(self, renderer):
        self.scene._update(renderer)
        self.lines.draw(renderer)
        self.nodes.draw(renderer)
        self.stale = False


class _CorticalSurface(Artist):
    """Batch the projected MRI triangles through one native renderer call."""
    def __init__(self, scene, colors):
        super().__init__()
        self.scene = scene
        self.colors = to_rgba_array(colors)
        self.set_zorder(2)
        self.set_rasterized(True)
        scene.axes.add_artist(self)

    def prepare(self, triangles, face_ids):
        order = np.argsort(-triangles[:, :, 2].mean(axis=1), kind="stable")
        self.projected = np.ascontiguousarray(triangles[order, :, :2])
        self.face_colors = np.repeat(self.colors[face_ids[order], None, :], 3, axis=1)
        self._image_key = None

    @allow_rasterization
    def draw(self, renderer):
        if not self.get_visible():
            return
        self.scene._update(renderer)
        left, bottom = np.floor(self.axes.bbox.min).astype(int)
        right, top = np.ceil(self.axes.bbox.max).astype(int)
        width, height = max(1, right - left), max(1, top - bottom)
        dpi = renderer.points_to_pixels(72.)
        image_key = (self.axes.transData.get_affine().get_matrix().tobytes(), left, bottom, width, height, dpi)
        if image_key != self._image_key:
            # Opaque compositing resolves overlapping folds before applying the slider once.
            # Applying alpha separately to thousands of faces would make a deeply folded
            # gyrus much more opaque than the percentage shown to the user.
            surface = RendererAgg(width, height, dpi)
            local = self.axes.transData + Affine2D().translate(-left, -bottom)
            ink = surface.new_gc()
            try:
                surface.draw_gouraud_triangles(ink, self.projected, self.face_colors, local.frozen())
            finally:
                ink.restore()
            # RendererAgg provides top-to-bottom rows; renderer.draw_image uses a lower origin.
            self._image = np.ascontiguousarray(np.asarray(surface.buffer_rgba())[::-1])
            self._image_key = image_key
        image = self._image
        opacity = self.get_alpha()
        if opacity is not None and opacity < 1:
            image = image.copy()
            image[:, :, 3] = np.rint(image[:, :, 3] * opacity).astype(np.uint8)
        gc = renderer.new_gc()
        try:
            gc.set_clip_rectangle(self.axes.bbox)
            renderer.draw_image(gc, left, bottom, image)
        finally:
            gc.restore()
        self.stale = False


class BrainScene:
    """Draw connections behind or in front of the surface according to the current camera."""
    def __init__(self, axes, vertices, faces, face_colors):
        self.axes = axes
        self.vertices = np.asarray(vertices, dtype=float)
        self.faces = np.asarray(faces, dtype=np.intp)
        # On a closed consistently wound surface a rear-facing facet can never be the
        # nearest visible surface. Keep both sides for open demonstration meshes.
        edges = np.concatenate([self.faces[:, [0, 1]], self.faces[:, [1, 2]], self.faces[:, [2, 0]]])
        _, ids, counts = np.unique(np.sort(edges, axis=1), axis=0, return_inverse=True, return_counts=True)
        winding = np.bincount(ids, weights=np.sign(edges[:, 1] - edges[:, 0]))
        a, b, c = self.vertices[self.faces].transpose(1, 0, 2)
        self.orientation = (np.sign(np.einsum("ij,ij->", a, np.cross(b - a, c - a)))
                            if np.all(counts == 2) and not np.any(winding) else 0)
        self.surface = _CorticalSurface(self, face_colors)
        self.rear = _NetworkLayer(self, 1.5)
        self.front = _NetworkLayer(self, 3)
        self.set_network([], [], [], [], [])

    def set_network(self, segments_xyz, edge_colors, edge_widths, node_xyz, node_colors):
        self.segments = np.asarray(segments_xyz, dtype=float).reshape(-1, 2, 3)
        self.edge_colors = to_rgba_array(edge_colors)
        self.widths = np.asarray(edge_widths, dtype=float)
        self.nodes = np.asarray(node_xyz, dtype=float).reshape(-1, 3)
        self.node_colors = to_rgba_array(node_colors)
        self._cache_key = None

    def set_transparency(self, percent):
        self.surface.set_visible(percent < 100)
        self.surface.set_alpha(1 - percent / 100)

    def _update(self, renderer):
        camera = self.axes.get_proj()
        scale = renderer.points_to_pixels(1.0)
        key = (camera.tobytes(), self.axes.bbox.width / scale, self.axes.bbox.height / scale,
               self.surface.get_visible())
        if key == self._cache_key:
            return
        segments = _project(self.segments, camera)
        nodes = _project(self.nodes, camera)
        indices = np.arange(len(segments))
        rear_nodes = np.zeros(len(nodes), dtype=bool)
        rear_lines = np.zeros(len(segments), dtype=bool)
        if self.surface.get_visible():
            triangles = _project(self.vertices, camera)[self.faces]
            face_ids = np.arange(len(triangles))
            if self.orientation:
                first = triangles[:, 1, :2] - triangles[:, 0, :2]
                second = triangles[:, 2, :2] - triangles[:, 0, :2]
                forward = self.orientation * (first[:, 0] * second[:, 1] - first[:, 1] * second[:, 0]) > 0
                triangles, face_ids = triangles[forward], face_ids[forward]
            self.surface.prepare(triangles, face_ids)
            # Classify the centers of short on-screen pieces, then join adjacent pieces with
            # the same visibility. Export DPI doesn't change where a line crosses the mesh.
            pixels = self.axes.transData.transform(segments[..., :2].reshape(-1, 2)).reshape(-1, 2, 2)
            lengths = np.linalg.norm(pixels[:, 1] - pixels[:, 0], axis=1)
            counts = np.maximum(1, np.ceil(lengths / (2.0 * scale)).astype(np.intp))
            segments, indices, rear_lines, rear_nodes = _split_network(segments, counts, nodes, triangles)
        for layer, select_lines, select_nodes in ((self.rear, rear_lines, rear_nodes),
                                                  (self.front, ~rear_lines, ~rear_nodes)):
            lines = np.flatnonzero(select_lines)
            lines = lines[np.argsort(-segments[lines, :, 2].mean(axis=1), kind="stable")]
            layer.lines.set_segments(segments[lines, :, :2])
            layer.lines.set_colors(self.edge_colors[indices[lines]])
            layer.lines.set_linewidths(self.widths[indices[lines]])
            points = np.flatnonzero(select_nodes)
            points = points[np.argsort(-nodes[points, 2], kind="stable")]
            layer.nodes.set_offsets(nodes[points, :2])
            layer.nodes.set_facecolors(self.node_colors[points])
        self._cache_key = key
