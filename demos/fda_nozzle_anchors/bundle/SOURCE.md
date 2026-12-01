# Source of the measurements

The ten archives in `raw/` are unmodified copies of the files published by the
U.S. Food and Drug Administration.

- **Publisher:** U.S. Food and Drug Administration, Center for Devices and
  Radiological Health, Office of Science and Engineering Laboratories (OSEL).
- **Repository:** https://github.com/OSEL-DAM/CFD-and-Blood-Damage-Benchmarks,
  folder `Nozzle/Data`, commit `76cdd3423845a398fc75f8121be4130caca4de90`
  (2026-05-13).
- **Data set:** Round Robin 1 Data Sets, Version 2.0, P. Hariharan and
  R. A. Malinauskas, FDA, doi:10.17917/C78G69.
- **Method paper:** Hariharan et al., "Multilaboratory particle image
  velocimetry analysis of the FDA benchmark nozzle model to support validation
  of computational fluid dynamics simulations", J. Biomech. Eng. 133(4):041002,
  2011, doi:10.1115/1.4003440.
- **Tool reference given in the repository at that commit:** RST26CV02.01,
  Catalog of Regulatory Science Tools. Questions about the catalog:
  RST_CDRH@fda.hhs.gov.

The SHA-256 of each archive is listed in `pack_manifest.json` and pinned in
`../build_anchors.py`. To compare with the source, download the same files from
the repository at the commit above and compute their SHA-256.

## Terms

The FDA repository states that the study was performed by employees of the
Federal Government in the course of their official duties, that under 17 U.S.C.
105 the work is not subject to copyright protection and is in the public
domain, and that it may be used, copied, modified and distributed without
restriction. It asks that derivative works carry a notice that they are derived
from it and that modified versions carry a notice that they have been modified.
It also states that use of the material implies no endorsement by the FDA and
confers no advantage in regulatory decisions.

## Notice of derivation

The archives in `raw/` are not modified. Everything under `anchors/` and the
file `evidence.json` are **derived** from them by `../build_anchors.py`:

- only the PIV experiment files are read (`experiment/PIV_*.txt`);
- only two sections of each file are used: the axial velocity along the axis
  (`plot-z-distribution-axial-velocity`) and the wall pressure
  (`plot-wall-distribution-pressure`);
- each value is divided by a nominal reference computed from the header of the
  same file (throat mean velocity, or throat dynamic pressure);
- values of different experiments at the same station are averaged, and their
  sample standard deviation is reported;
- stations reported by fewer than three experiments are left out;
- published numbers are rounded to six decimal places.

The radial profiles, the Reynolds and shear stresses, the wall shear stress and
the jet width contained in the same files are not converted. The publications
in the FDA repository are not copied here.

This derived work is not endorsed by the FDA.
