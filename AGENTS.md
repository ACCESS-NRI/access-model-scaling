# AGENTS.md

Guidance for AI coding agents working in `access-model-scaling`.

Each notebook here is a profiling study of one ACCESS configuration, written with
[access-profiling](https://github.com/ACCESS-NRI/access-profiling). Before writing or changing one, read the guide to
writing a study notebook, which `python -m access.profiling guide` prints for the version installed.

- To start a new study of a Payu model, copy the notebook of the closest kind: `ACCESS-OM3/dev-MC_100km_jra_ryf.ipynb`
  for a scaling study, `ACCESS-ESM1.6/piControl-2.0.ipynb` for one whose components are Payu submodels, and
  `ACCESS-OM3/dev-MC_100km_jra_ryf_cice_blocks.ipynb` for a comparison of configurations. Replace what the notebook
  pins for its own study: the commit or the tag of its control, and the modules and the directories of its control
  options. The ESM1.6 notebook, for example, declares its own control at `release-piControl-2.0` and loads a
  pre-release module.
- To start a new study of a Cylc Rose suite, follow the Cylc Rose suites page of the access-profiling documentation,
  which plans and generates the suites. The ACCESS-AM3 and ACCESS-rAM3 notebooks here copy and edit their suites by
  hand, from before the package could, and are not the pattern for a new study. Give each study a working directory of
  its own.
- Show the plan, the cell that ends with `plan`, and stop there. Generating, running, archiving and deleting submit PBS
  jobs charged to a project, or change the study on disk, and so do the cells of the ACCESS-AM3 and ACCESS-rAM3
  notebooks that clone a control or copy suites: leave those cells to a person unless you are asked to run them.
- Most of these studies have run, and their experiments are read from their archives on `/g/data`. An experiment
  archived by an earlier version of access-profiling has no record of its layout, so a plan lists that layout as new,
  and generating it would run it again. Read the plan's count of the experiments already held before generating, and
  plan only the sizes to add. The CICE6 block size study has not run yet.
- The outputs of a notebook come from running it on Gadi. A notebook changed anywhere else has the outputs of its
  changed cells cleared, never written by hand.
