# ICBM152 display surface

BIAWWT uses the publicly distributed ICBM 152 nonlinear asymmetrical average 2009c human MRI template to provide spatial context for EEG sensor networks. The two folded surfaces were reconstructed from its TemplateFlow 1 mm anatomical segmentation. They depict the cerebral hemispheres around the middle of the cortical ribbon. They do not depict an individual participant's anatomy, a cortical parcellation, or EEG sources. Electrode and line colors represent sensor statistics. Shading of the anatomical mesh represents geometry only.

## Source and permission

- Atlas by V. Fonov, A. C. Evans, K. Botteron, C. R. Almli, R. C. McKinstry, and D. L. Collins. [ICBM152 template metadata](https://github.com/templateflow/tpl-MNI152NLin2009cAsym/blob/15d7c02160f79f5218d2545b4febebeecc11531d/template_description.json), [atlas publication](https://doi.org/10.1016/j.neuroimage.2010.07.033).
- [Source image, TemplateFlow](https://templateflow.s3.amazonaws.com/tpl-MNI152NLin2009cAsym/tpl-MNI152NLin2009cAsym_res-01_seg-aseg_dseg.nii.gz) · [pinned archive entry](https://github.com/templateflow/tpl-MNI152NLin2009cAsym/blob/15d7c02160f79f5218d2545b4febebeecc11531d/tpl-MNI152NLin2009cAsym_res-01_seg-aseg_dseg.nii.gz).
- Source SHA-256 `0bb033414fbbd6df626d063b73801a14c71fb33b83204585f2aa1fbb4aef60dd`.
- The [licence accompanying the dataset](https://github.com/templateflow/tpl-MNI152NLin2009cAsym/blob/15d7c02160f79f5218d2545b4febebeecc11531d/LICENSE) permits use, modification and redistribution for any purpose with the copyright notice retained. The original notice is included in `LICENSE-ICBM152.txt`. Redistribute that file with the derived surface.

## Geometry

`scripts/build_brain_surface.py` extracts a mid-ribbon isosurface for each cerebral hemisphere from the aseg labels, smooths the distance field at 0.85 mm and simplifies each hemisphere to 7,000 triangles. The script applies the source NIfTI affine and a rigid transformation based on the ICBM reference nasion and preauricular points, following the MNE head coordinate convention (x right, y forward, z up), with millimetres in the bundled mesh. The reference landmarks are from [Cutini et al., Table 1](https://doi.org/10.1016/j.neuroimage.2010.09.030) as documented in the [Cedalion ICBM-152 example](https://doc.ibs.tu-berlin.de/cedalion/doc/dev/examples/head_models/48_headmodel_landmarks_verification.html).

Where a recording has adequate coverage of known scalp sensors, the viewer estimates a single orientation-preserving similarity from MNE's standard 10–20 montage to the recording's head coordinates, transforming only the template. It displays the fit's RMS error. Missing or unsuitable sensor geometry leaves the template at its reference pose. This visual approximation is not participant-specific MRI registration or source reconstruction.

The bundled data can be regenerated with `python scripts/build_brain_surface.py <source_image.nii.gz> assets/brain/icbm152_cortex.npz` using Nibabel, SciPy, scikit-image, MNE, NumPy and VTK. The normal desktop viewer loads the small finished asset offline and its rendering only uses NumPy, MNE, Matplotlib and Pillow.
