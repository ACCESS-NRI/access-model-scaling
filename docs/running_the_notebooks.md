# Running the notebooks

The notebooks need to be run on NCI Gadi, as one of the steps is running the
models to generate the model outputs. However, if you're working with existing
data, you can run the notebook on whichever machine the data lives on.

## 1. Getting the notebooks

Cloning the repository is the easiest way to get the notebooks.

On Gadi, you'll probably want to clone the repository somewhere on scratch.

```bash
cd /scratch/$PROJECT/$USER
git clone https://github.com/ACCESS-NRI/access-models-scaling.git
cd access-models-scaling
```

## 2. Creating a virtual environment

Before starting the notebook, a Python virtual environment can be used to ensure all the
dependencies are accessible.

Create a virtual environment with a recent-ish version of Python.

```bash
# on gadi:
module load python3/3.12.1
python -m venv .venv
. .venv/bin/activate
```

## 3. Install dependencies and register environment

The dependencies will be enough to run the notebook, run the models, and then process the timing data.

```bash
pip install -r requirements.txt
```

## 4. Start the notebook

This can be done on the login node (e.g. through VSCode) or NCI ARE. If through ARE:
* remember to set the path to your venv in the Advanced Settings -> Python or Conda virtual environment base.
* A "small" compute size will be enough as not a lot of compute is happening.
* If you plan on generating the data from scratch, you can either set a long walltime eg. 12h, or start a short job to launch the jobs, then start a job later to process the results.

## Converting archives made with earlier versions of access-profiling

The notebooks use access-profiling 1.0. Archives of experiments made with access-profiling 0.1 or 0.2 can still be
read, but access-profiling 1.0 does not know which layout each of them ran, so the notebook would plan and run those
layouts again. Some of these archives also hold links to absolute paths, which access-profiling 1.0 refuses to extract.
`scripts/convert_archives.py` converts the archives of a study to the new format, without running anything again. Name
the study by the path of its notebook, without the extension, and try a dry run first:

```bash
python scripts/convert_archives.py ACCESS-OM3/dev-MC_100km_jra_ryf --dry-run
python scripts/convert_archives.py ACCESS-OM3/dev-MC_100km_jra_ryf
```

The original archives are kept in a `pre-1.0-archives` directory in the archive directory. `--list` lists the studies
and their directories, and `--help` explains the other options.
