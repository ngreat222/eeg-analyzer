"""Rebuild the optional development-time atlas asset from the pinned TemplateFlow aseg."""
import argparse
import hashlib
from pathlib import Path

import nibabel as nib
import numpy as np
from mne.transforms import apply_trans, get_ras_to_neuromag_trans
from scipy import ndimage
from skimage.measure import marching_cubes
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray, vtk_to_numpy
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkPolyDataConnectivityFilter, vtkQuadricDecimation, vtkTriangleFilter


SOURCE_SHA256 = "0bb033414fbbd6df626d063b73801a14c71fb33b83204585f2aa1fbb4aef60dd"
# ICBM reference fiducials in MNI RAS mm, Cutini et al. (2011), Table 1.
MNI_TO_HEAD = get_ras_to_neuromag_trans([0, 84, -43], [-75.09, -19.49, -47.98], [76, -19.45, -47.7])


def hemisphere(data, white_label, other_labels, affine):
    white = data == white_label
    outer = white | np.isin(data, other_labels)
    # Crop in voxel space, keeping a background margin for distance transforms.
    ijk = np.array(np.where(outer))
    lower = np.maximum(0, ijk.min(axis=1) - 5)
    upper = np.minimum(data.shape, ijk.max(axis=1) + 6)
    region = tuple(slice(lo, hi) for lo, hi in zip(lower, upper))
    white = white[region]
    outer = ndimage.binary_fill_holes(outer[region])
    # Mid-ribbon surface between gray/white and gray/exterior boundaries.
    field = ndimage.distance_transform_edt(outer) - ndimage.distance_transform_edt(~white)
    field = ndimage.gaussian_filter(field, .85)
    v, f, _, _ = marching_cubes(field, level=0, allow_degenerate=False)
    p = vtkPoints()
    p.SetData(numpy_to_vtk(np.array(v, dtype=np.float32), deep=True))
    cells = vtkCellArray()
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, 3 * len(f) + 1, 3, dtype=np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(np.ascontiguousarray(f, dtype=np.int64).ravel(), deep=True))
    mesh = vtkPolyData()
    mesh.SetPoints(p)
    mesh.SetPolys(cells)
    largest = vtkPolyDataConnectivityFilter()
    largest.SetInputData(mesh)
    largest.SetExtractionModeToLargestRegion()
    largest.Update()
    decimate = vtkQuadricDecimation()
    decimate.SetInputConnection(largest.GetOutputPort())
    decimate.SetTargetReduction(1 - 7000 / largest.GetOutput().GetNumberOfPolys())
    decimate.VolumePreservationOn()
    triangles = vtkTriangleFilter()
    triangles.SetInputConnection(decimate.GetOutputPort())
    triangles.Update()
    result = triangles.GetOutput()
    vertices = vtk_to_numpy(result.GetPoints().GetData()) + lower
    vertices = apply_trans(MNI_TO_HEAD, nib.affines.apply_affine(affine, vertices))
    faces = vtk_to_numpy(result.GetPolys().GetConnectivityArray()).reshape(-1, 3).astype(np.int32)
    a, b, c = vertices[faces].transpose(1, 0, 2)
    if np.einsum("ij,ij->", a, np.cross(b, c)) < 0:
        faces = faces[:, [0, 2, 1]]
    return vertices.astype(np.float32), faces


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("aseg", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if hashlib.sha256(args.aseg.read_bytes()).hexdigest() != SOURCE_SHA256:
        parser.error("input does not match the documented TemplateFlow source")
    image = nib.load(args.aseg)
    data = np.asanyarray(image.dataobj)
    # FreeSurfer aseg IDs: cortex plus same-side deep cerebral structures. Each
    # hemisphere is reconstructed separately; cerebellum and brainstem are excluded.
    left, fl = hemisphere(data, 2, (3, 4, 5, 10, 11, 12, 13, 17, 18, 26, 28, 30, 31), image.affine)
    right, fr = hemisphere(data, 41, (42, 43, 44, 49, 50, 51, 52, 53, 54, 58, 60, 62, 63), image.affine)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(args.output, vertices=np.vstack((left, right)), faces=np.vstack((fl, fr + len(left))))
