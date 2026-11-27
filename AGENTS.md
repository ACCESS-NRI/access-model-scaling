# AGENTS.md

Guidance for AI coding agents working in `access-model-scaling`.

Each notebook here is a profiling study of one ACCESS configuration, written with
[access-profiling](https://github.com/ACCESS-NRI/access-profiling). Before writing or changing one, read the guide to
writing a study notebook, which `python -m access.profiling guide` prints for the version installed.

- To start a new study, copy the notebook of the closest kind: `ACCESS-OM3/dev-MC_100km_jra_ryf.ipynb` for a scaling
  study of a Payu model, `ACCESS-ESM1.6/piControl-2.0.ipynb` for one whose components are Payu submodels,
  `ACCESS-OM3/dev-MC_100km_jra_ryf_cice_blocks.ipynb` for a comparison of configurations, and
  `ACCESS-AM3/release-n96e-3.0/nci_access_am3.ipynb` for a Cylc Rose suite.
- Show the plan, the cell that ends with `plan`, and stop there. Generating, running, archiving and deleting submit PBS
  jobs charged to a project, or change the study on disk: leave those cells to a person unless you are asked to run them.
- The studies have run already, and their experiments are read from their archives on `/g/data`. Those made by earlier
  versions of access-profiling have no record of their layouts, so their plan lists every layout as new, and generating
  it would run the whole study again.
- The outputs of a notebook come from running it on Gadi. A notebook changed anywhere else has the outputs of its
  changed cells cleared, never written by hand.
