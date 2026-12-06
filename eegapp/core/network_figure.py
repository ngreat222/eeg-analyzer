"""Sensor-level connectivity figures. All panels use the same unthresholded matrix."""

import numpy as np
from matplotlib import colormaps
from matplotlib.collections import LineCollection
from matplotlib.colorbar import ColorbarBase
from matplotlib.colors import Normalize
from matplotlib.figure import Figure
from matplotlib.patches import Circle, PathPatch
from matplotlib.path import Path
from matplotlib.tri import Triangulation

from ..figure_brand import credit_figure
from .brain_surface import BRAIN_VIEWS, brain_projections_for_sensors


INK = "#233044"
EDGE_COLORS = colormaps["turbo"]
NODE_COLORS = colormaps["Blues"]


def _display_edges(matrix, limit):
    rows, cols = np.triu_indices(len(matrix), 1)
    values = matrix[rows, cols]
    threshold = float(values.mean())
    selected = np.flatnonzero(values > threshold)
    if len(values) == 1:
        selected = np.flatnonzero(values > 0)
    elif values.min() == values.max():
        selected = selected[:0]
    # Draw stronger edges last. Stable ordering resolves ties at the display limit.
    rank = np.argsort(-values[selected], kind="stable")[:limit]
    selected = selected[rank[::-1]]
    return np.column_stack((rows[selected], cols[selected])), values[selected], threshold


def _sensor_projection(positions):
    finite = np.isfinite(positions).all(axis=1)
    valid = np.flatnonzero(finite & np.any(positions != 0, axis=1))
    if len(valid) < 4:
        return None, "可定位的电极不足 4 个"
    xyz = positions[valid] * 1000  # MNE reports head coordinates in metres; the MRI uses mm.
    if np.linalg.matrix_rank(xyz - xyz.mean(axis=0), tol=1e-6) < 2:
        return None, "电极位置重合或共线"
    # Azimuthal equidistant scalp projection about the vertex in MNE head coordinates.
    radius = np.arctan2(np.hypot(xyz[:, 0], xyz[:, 1]), xyz[:, 2])
    azimuth = np.arctan2(xyz[:, 1], xyz[:, 0])
    scalp = np.column_stack((np.cos(azimuth), np.sin(azimuth))) * radius[:, None]
    scalp /= max(np.pi / 2, radius.max())
    if len(np.unique(scalp.round(7), axis=0)) != len(scalp):
        return None, "电极位置重合"
    if np.linalg.matrix_rank(scalp - scalp.mean(axis=0), tol=1e-7) < 2:
        return None, "电极位置共线"
    try:
        triangles = Triangulation(scalp[:, 0], scalp[:, 1])
    except (ValueError, RuntimeError):
        return None, "电极位置无法形成头皮图"
    return (valid, xyz, triangles), ""


def _panel(ax, title):
    ax.set_aspect("equal")
    ax.set_axis_off()
    ax.set_title(title, color=INK, fontsize=10, pad=3)


def _head_view(ax, title, xyz, anatomy, edges, weights, nodes, names, node_norm):
    _panel(ax, title)
    top = title == "俯视"
    horizontal, vertical, depth = BRAIN_VIEWS[title]
    xy = np.column_stack((xyz @ horizontal, xyz @ vertical))
    frontness = xyz @ depth
    raster, extent = anatomy
    ax.imshow(raster, extent=extent, origin="upper", interpolation="bilinear", alpha=.91)
    if len(edges):
        colors = EDGE_COLORS(weights)
        near = frontness[edges].mean(axis=1) >= np.median(frontness)
        colors[:, 3] = np.where(near | top, .82, .35)
        ax.add_collection(LineCollection(xy[edges], colors=colors, linewidths=.45 + 1.55 * weights))
    ax.scatter(*xy.T, c=nodes, norm=node_norm, cmap=NODE_COLORS, s=19 if top else 12,
               edgecolors="#586879", linewidths=.4, zorder=3)
    if top:
        # Nearby electrodes overlap in an orthographic view. The ring carries
        # every name; label the most spatially separated ones here first.
        selected = [int(np.argmin(np.linalg.norm(xy, axis=1)))]
        distance = np.linalg.norm(xy - xy[selected[0]], axis=1)
        spacing = max(12, .15 * np.ptp(xy, axis=0).max())
        while distance.max() >= spacing:
            index = int(np.argmax(distance))
            selected.append(index)
            distance = np.minimum(distance, np.linalg.norm(xy - xy[index], axis=1))
        for index in selected:
            ax.annotate(names[index], xy[index], xytext=(2, 3), textcoords="offset points",
                        fontsize=6.2, color=INK, zorder=4)
    lo = np.minimum(xy.min(axis=0), [extent[0], extent[2]])
    hi = np.maximum(xy.max(axis=0), [extent[1], extent[3]])
    margin = .085 * max(hi - lo)
    ax.set(xlim=(lo[0] - margin, hi[0] + margin), ylim=(lo[1] - margin, hi[1] + margin))


def _scalp_map(ax, triangles, nodes, node_norm):
    _panel(ax, "节点连接强度")
    ax.add_patch(Circle((0, 0), 1.03, ec="#98a7b4", fc="#f3f5f7", lw=.9))
    ax.plot([-.12, 0, .12], [1.025, 1.14, 1.025], color="#98a7b4", lw=.9)
    # Limit interpolation to the measured electrodes' convex hull.
    ax.tripcolor(triangles, nodes, shading="gouraud", cmap=NODE_COLORS, norm=node_norm, zorder=2)
    ax.scatter(triangles.x, triangles.y, s=4, color=INK, zorder=3)
    ax.set(xlim=(-1.15, 1.15), ylim=(-1.10, 1.17))


def _connection_ring(ax, names, order, edges, weights, nodes, node_norm):
    _panel(ax, "电极连接圆环")
    n = len(names)
    theta = np.empty(n)
    theta[order] = np.pi / 2 - np.arange(n) * 2 * np.pi / n
    points = np.column_stack((np.cos(theta), np.sin(theta)))
    ax.add_patch(Circle((0, 0), 1, fill=False, ec="#d7dfe6", lw=1.2))
    for (left, right), weight in zip(edges, weights):
        path = Path([points[left], (0, 0), points[right]], [Path.MOVETO, Path.CURVE3, Path.CURVE3])
        ax.add_patch(PathPatch(path, fill=False, ec=EDGE_COLORS(weight),
                               lw=.45 + 1.55 * weight, alpha=.8))
    ax.scatter(*points.T, c=nodes, norm=node_norm, cmap=NODE_COLORS, s=16,
               edgecolors="#586879", linewidths=.45, zorder=3)
    size = 7 if n <= 32 else (5.5 if n <= 96 else 4)
    for name, (x, y), angle in zip(names, points, np.degrees(theta)):
        right = x >= 0
        ax.text(x * 1.10, y * 1.10, name, color=INK, fontsize=size,
                ha="left" if right else "right", va="center",
                rotation=angle if right else angle + 180, rotation_mode="anchor")
    ax.set(xlim=(-1.54, 1.54), ylim=(-1.50, 1.50))


def network_figure(names, positions, matrix, node_values, title, max_edges=60, node_vmax=None):
    """Build a five-view, scalp and circular figure for absolute Pearson correlations.

    Coordinates are in the MNE head frame (x right, y forward, z up); missing
    coordinates may be NaN. Every channel appears in the ring. Node values are
    mean off-diagonal strengths before pruning. Supply the same node_vmax when
    comparing figures; the default 0–1 scale is comparable across all records.
    """
    names = [str(name) for name in names]
    n = len(names)
    matrix = np.asarray(matrix, dtype=float)
    nodes = np.asarray(node_values, dtype=float)
    if n < 2 or len(set(names)) != n or matrix.shape != (n, n) or nodes.shape != (n,):
        raise ValueError("连接矩阵和节点强度须与至少两个互不重复的电极一一对应。")
    if (not np.isfinite(matrix).all() or not np.allclose(matrix, matrix.T)
            or np.any((matrix < 0) | (matrix > 1))):
        raise ValueError("绝对相关矩阵须为 0 至 1 之间的有限对称矩阵。")
    if not np.isfinite(nodes).all() or np.any((nodes < 0) | (nodes > 1)):
        raise ValueError("节点连接强度须为 0 至 1 之间的有限数值。")
    if not isinstance(max_edges, (int, np.integer)) or max_edges < 1:
        raise ValueError("显示连接条数须为正整数。")
    vmax = 1.0 if node_vmax is None else float(node_vmax)
    if not np.isfinite(vmax) or vmax <= 0:
        raise ValueError("节点色标上限须为有限正数。")
    positions = np.full((n, 3), np.nan) if positions is None else np.asarray(positions, dtype=float)
    if positions.shape != (n, 3):
        raise ValueError("每个电极须提供三个头部坐标，缺失坐标可填 NaN。")

    edges, weights, threshold = _display_edges(matrix, max_edges)
    node_norm = Normalize(0, vmax, clip=True)
    projection, notice = _sensor_projection(positions)
    figure = Figure(figsize=(10.8, 6.1), dpi=100, facecolor="white")
    figure.suptitle(str(title), y=.98, fontsize=14, color=INK)
    order = np.arange(n)
    if projection is None:
        ring_ax = figure.add_axes([.20, .19, .60, .68])
        note = f"{notice}，以圆环显示全部 {n} 个电极"
    else:
        valid, xyz, triangles = projection
        inverse = np.full(n, -1)
        inverse[valid] = np.arange(len(valid))
        located_edges = inverse[edges]
        both_located = (located_edges >= 0).all(axis=1)
        projected_brain, registration = brain_projections_for_sensors(names, positions * 1000)
        # Use the same selected pairs in each view, omitting unlocated endpoints only.
        grid = figure.add_gridspec(2, 4, left=.025, right=.975, bottom=.25, top=.875,
                                   wspace=.09, hspace=.22, width_ratios=[1, 1.45, 1, 1.3])
        views = [(grid[0, 0], "左侧"), (grid[1, 0], "前方"), (grid[:, 1], "俯视"),
                 (grid[0, 2], "右侧"), (grid[1, 2], "后方")]
        located_names = [names[i] for i in valid]
        for slot, label in views:
            _head_view(figure.add_subplot(slot), label, xyz, projected_brain[label],
                       located_edges[both_located], weights[both_located], nodes[valid], located_names, node_norm)
        _scalp_map(figure.add_subplot(grid[0, 3]), triangles, nodes[valid], node_norm)
        azimuth = np.arctan2(triangles.x, triangles.y) % (2 * np.pi)
        order = np.r_[valid[np.argsort(azimuth, kind="stable")], np.flatnonzero(inverse < 0)]
        ring_ax = figure.add_subplot(grid[1, 3])
        note = f"ICBM152 群体 MRI 模板 · {registration}\n头皮电极 {len(valid)}/{n} 个可定位 · 圆环含全部电极"
    _connection_ring(ring_ax, names, order, edges, weights, nodes, node_norm)
    for left, label, palette, norm in [
        (.10, "连接强度 |Pearson r|", EDGE_COLORS, Normalize(0, 1)),
        (.59, "节点强度（平均 |r|）", NODE_COLORS, node_norm),
    ]:
        bar = ColorbarBase(figure.add_axes([left, .156, .31, .015]), cmap=palette,
                           norm=norm, orientation="horizontal")
        bar.ax.tick_params(labelsize=7, colors=INK, length=2)
        bar.ax.set_title(label, fontsize=8, color=INK, pad=3)
    edge_note = (f"唯一通道对 |r| = {threshold:.3f}" if n == 2 else
                 f"显示 {len(edges)} 条高于均值（{threshold:.3f}）的连接")
    figure.text(.5, .006, f"{note}   ·   {edge_note}",
                color=INK, ha="center", va="bottom", fontsize=7.5)
    credit_figure(figure)
    return figure
