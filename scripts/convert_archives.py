#!/usr/bin/env python3
"""Converts the archives of a scaling study made with access-profiling 0.1 or 0.2 to the format of access-profiling 1.0.

access-profiling 1.0 keeps a record as the first member of each archive, `access-profiling.json`. The record states
the layout the experiment was given and what the study changed beyond it, which is how a manager tells that its study
already holds a layout, so that `plan_scaling_experiments` does not plan it again. Archives written by earlier versions
have no record. Version 1.0 still finds them, but it knows nothing about them, so it plans their layouts again under
new names. Earlier versions also kept symlinks as they were, and a link to an absolute path, such as the `work` and
`share` links of a Cylc run directory, stops version 1.0 from extracting the archive at all.

For each archive of the study that has no record, this script:

1. Extracts the archive, leaving out what access-profiling 1.0 refuses to extract: links to absolute paths, links
   that point out of the archive, and special files.
2. Reads the CPUs and the layout the experiment ran back from its files, as access-profiling 1.0 does for an
   experiment it knows nothing about. Where the files state a component's cores but not its process grid, as the
   `config.yaml` of a Payu experiment does, the grid is taken from the file the component reads it from: the UM's
   from `atmosphere/um_env.yaml` and MOM5's from `ocean/input.nml`.
3. Writes the archive again, with the record first and without the members left out in step 1, and checks that it
   extracts as access-profiling 1.0 extracts it.

The experiments keep their names. The original archives are kept in a backup directory, by default `pre-1.0-archives`
in the archive directory, which access-profiling does not look into. The study file is given an entry naming the
converted archives, so that the study's history says what was done to it.

An archive whose layout cannot be read is left as it is, unless `--without-layout` is passed. That is what naming the
wrong study looks like, since the application of one study reads no layout from the files of another, and converting
its archives would record the wrong application in the study file. Archives that already have a record are left as
they are too, so running the script again converts only what it did not convert before.

The studies of the notebooks of this repository are known by the path of their notebook, without its extension:

    python scripts/convert_archives.py ACCESS-OM3/dev-MC_100km_jra_ryf --dry-run
    python scripts/convert_archives.py ACCESS-OM3/dev-MC_100km_jra_ryf

Run `python scripts/convert_archives.py --list` to list them. From Python, `convert_archives` converts the archives of
any manager:

    from convert_archives import convert_archives
    convert_archives(manager, dry_run=True)

The script was written against access-profiling 1.0.0 and uses some of its private methods, the ones its managers use
to read an experiment's layout and its study file.
"""

import argparse
import gzip
import io
import json
import logging
import os
import shutil
import sys
import tarfile
import tempfile
import time
import zlib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path

import pandas as pd
from access.config import ComponentLayout, FortranNMLParser, ParallelComponent, YAMLParser
from access.profiling import CylcRoseManager, OM3Configuration, PayuManager
from access.profiling.experiment import RECORD_FILENAME, RECORD_VERSION
from access.profiling.manager import STUDY_FILENAME, ProfilingManager
from access.profiling.models.components import MOM5Component, UMComponent
from access.profiling.models.esm16 import ESM16_PI_CONTROL
from access.profiling.models.om3 import OM3_100KM_CICE6, OM3_MC_25KM, OM3_MC_100KM, OM3_MC_PANAN4KM_ISF
from access.profiling.models.um_suites import AM3_N96E, AM3_N512E, RAM3

logger = logging.getLogger("convert_archives")

BACKUP_DIRNAME = "pre-1.0-archives"
"""The directory of the archive directory that the original archives are kept in, unless another one is given."""

HISTORY_CALL = "scripts/convert_archives.py"
"""What the entry this script adds to the history of a study says was called."""

# What reading a damaged archive raises, as a truncated one does once its end is reached.
_UNREADABLE = (tarfile.TarError, EOFError, zlib.error, gzip.BadGzipFile)


@dataclass(frozen=True)
class Study:
    """A study of one of the notebooks of this repository, as its manager is built there.

    Args:
        manager (type[ProfilingManager]): The class of the notebook's manager.
        application (object): The notebook's application.
        work_dir (str): The notebook's working directory.
        archive_dir (str): The notebook's archive directory.
    """

    manager: type[ProfilingManager]
    application: object
    work_dir: str
    archive_dir: str


_SCRATCH = "/scratch/tm70/model_scaling"
_GDATA = "/g/data/tm70/model_scaling"

STUDIES: dict[str, Study] = {
    "ACCESS-ESM1.6/piControl-2.0": Study(
        PayuManager,
        ESM16_PI_CONTROL,
        f"{_SCRATCH}/ACCESS-ESM1.6/piControl-2.0",
        f"{_GDATA}/ACCESS-ESM1.6/piControl-2.0/archive",
    ),
    "ACCESS-OM3/dev-MC_100km_jra_ryf": Study(
        PayuManager,
        OM3_MC_100KM,
        f"{_SCRATCH}/ACCESS-OM3/dev-MC_100km_jra_ryf",
        f"{_GDATA}/ACCESS-OM3/dev-MC_100km_jra_ryf/archive",
    ),
    "ACCESS-OM3/dev-MC_25km_jra_ryf": Study(
        PayuManager,
        OM3_MC_25KM,
        f"{_SCRATCH}/ACCESS-OM3/MC_25km_jra_ryf",
        f"{_GDATA}/ACCESS-OM3/MC_25km_jra_ryf/archive",
    ),
    "ACCESS-OM3/dev-MCW_100km_era_iaf": Study(
        PayuManager,
        OM3Configuration(name="MCW-100km", sea_ice=OM3_100KM_CICE6, waves=True),
        f"{_SCRATCH}/ACCESS-OM3/dev-MCW_100km_era_iaf_reruns",
        f"{_GDATA}/ACCESS-OM3/dev-MCW_100km_era_iaf/archive",
    ),
    "ACCESS-rOM3/panan4km_iceshelf": Study(
        PayuManager,
        OM3_MC_PANAN4KM_ISF,
        f"{_SCRATCH}/ACCESS-rOM3/panan4km-iceshelf",
        f"{_GDATA}/ACCESS-rOM3/panan4km-iceshelf/archive",
    ),
    "ACCESS-AM3/release-n96e-3.0/nci_access_am3": Study(
        CylcRoseManager,
        AM3_N96E,
        f"{_SCRATCH}/ACCESS-AM3/release-n96e-3.0",
        f"{_GDATA}/ACCESS-AM3/release-n96e-3.0",
    ),
    "ACCESS-AM3/release-n512e-1.0/nci_access_am3": Study(
        CylcRoseManager,
        AM3_N512E,
        f"{_SCRATCH}/ACCESS-AM3/release-n512e-1.0",
        f"{_GDATA}/ACCESS-AM3/release-n512e-1.0",
    ),
    "ACCESS-rAM3/u-by395/nci_access_ram3": Study(
        CylcRoseManager,
        RAM3,
        f"{_SCRATCH}/ACCESS-rAM3/u-by395",
        f"{_GDATA}/ACCESS-rAM3/u-by395",
    ),
}


@dataclass
class Conversion:
    """What converting one archive did, or would do on a dry run.

    Attributes:
        name (str): The name of the experiment, which is that of its archive.
        action (str): What was done to the archive: "converted", "would convert" on a dry run, "skipped" where its
            layout could not be read, or "unreadable" where the archive itself could not be read to its end.
        ncpus (int | None): The CPUs the experiment occupied, or None where they could not be read.
        key (str | None): The key of the layout the record states, or None where it states none.
        dropped (list[str]): The members of the archive left out, each with the reason.
        notes (list[str]): Why the CPUs or the layout could not be read, where they could not.
    """

    name: str
    action: str = ""
    ncpus: int | None = None
    key: str | None = None
    dropped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def _um_grid(exp_path: Path) -> tuple[int, ...]:
    """Returns the UM's process grid, from the file `UMComponent.config_changes` writes it into."""
    env = YAMLParser().load(exp_path / "atmosphere" / "um_env.yaml")
    return int(env["UM_ATM_NPROCX"]), int(env["UM_ATM_NPROCY"])


def _mom5_grid(exp_path: Path) -> tuple[int, ...]:
    """Returns MOM5's process grid, from the file `MOM5Component.config_changes` writes it into."""
    namelist = FortranNMLParser().load(exp_path / "ocean" / "input.nml")
    return tuple(int(ranks) for ranks in namelist["ocean_model_nml"]["layout"])


# How to read the process grid of a component whose layout, as access-profiling reads it back, has none.
_GRID_READERS: dict[type, Callable[[Path], tuple[int, ...]]] = {UMComponent: _um_grid, MOM5Component: _mom5_grid}


def complete_decompositions(application, layout: ComponentLayout, exp_path: Path) -> ComponentLayout:
    """Returns a layout read back from an experiment's files, with the process grids the files leave out.

    A layout read back from a Payu experiment states each component's cores, but not how the component divides its
    domain, which a layout found by the search does. A component whose domain divides one way only over its ranks, or
    that has no domain, is given that decomposition. One whose domain divides several ways is given the one the file
    it reads its grid from states.

    Args:
        application: The application of the study.
        layout (ComponentLayout): The layout read back.
        exp_path (Path): The experiment directory.

    Returns:
        ComponentLayout: The layout, with a decomposition for every component that has a domain.

    Raises:
        ValueError: If a component of the layout is not one of the application, or if the process grid of a
            component cannot be told.
    """
    readers = {
        component.name: reader
        for component in getattr(application, "components", ())
        for kind, reader in _GRID_READERS.items()
        if isinstance(component, kind)
    }
    return _complete(application.parallel_component, layout, readers, exp_path)


def _complete(
    component: ParallelComponent,
    layout: ComponentLayout,
    readers: dict[str, Callable[[Path], tuple[int, ...]]],
    exp_path: Path,
) -> ComponentLayout:
    """Returns the layout of a component, with the decompositions its files leave out (see complete_decompositions)."""
    if layout.sub_layouts:
        children = {child.name: child for child in component.subcomponents}
        unknown = [sub.name for sub in layout.sub_layouts if sub.name not in children]
        if unknown:
            raise ValueError(f"The layout gives cores to {unknown}, which {component.name} does not run.")
        subs = tuple(_complete(children[sub.name], sub, readers, exp_path) for sub in layout.sub_layouts)
        return replace(layout, sub_layouts=subs)
    if layout.decomposition is not None:
        return layout
    candidates = list(component.iter_decompositions(layout.n_ranks))
    if len(candidates) > 1:
        reader = readers.get(component.name)
        if reader is None:
            raise ValueError(
                f"{component.name} can divide its domain over its {layout.n_ranks} ranks {len(candidates)} ways, and "
                "this script does not know which file says which one it used."
            )
        grid = reader(exp_path)
        candidates = [candidate for candidate in candidates if candidate.grid.shape == grid]
        if not candidates:
            raise ValueError(
                f"The files of the experiment give {component.name} the process grid {grid}, which is not a grid of "
                f"its {layout.n_ranks} ranks."
            )
    return replace(layout, decomposition=candidates[0])


def has_record(archive: Path) -> bool:
    """Returns whether an archive holds a record, which access-profiling 1.0 writes as its first member.

    Raises:
        tarfile.TarError, EOFError, OSError: If the archive cannot be read.
    """
    with tarfile.open(archive) as tar:
        first = tar.next()
        return first is not None and first.name == RECORD_FILENAME


def _dropping(dropped: dict[int, str]) -> Callable[[tarfile.TarInfo, str], tarfile.TarInfo | None]:
    """Returns an extraction filter that leaves out what the `data` filter refuses, noting it, rather than failing."""

    def keep(member: tarfile.TarInfo, path: str) -> tarfile.TarInfo | None:
        try:
            return tarfile.data_filter(member, path)
        except tarfile.FilterError as error:
            target = f" -> {member.linkname}" if member.issym() or member.islnk() else ""
            dropped[member.offset] = f"{member.name}{target}: {type(error).__name__}"
            return None

    return keep


def _read_experiment(manager: ProfilingManager, conversion: Conversion, root: Path, label: str) -> dict | None:
    """Reads the CPUs and the layout of an extracted experiment into its conversion, and returns its layout's dict.

    What cannot be read is noted, with the path of the extracted directory replaced by the name of the archive.
    """

    def note(what: str, error: Exception) -> None:
        conversion.notes.append(f"{what}: {type(error).__name__}: {error}".replace(str(root), label))

    exp_path = root / "experiment"
    run_path = root / "runs" if (root / "runs").is_dir() else None
    # Whatever the readers raise, as access-profiling's managers catch it when they parse: the parsers of YAML,
    # namelists and NUOPC files raise errors of their own.
    try:
        conversion.ncpus = manager.parse_ncpus(exp_path, run_path)
    except Exception as error:  # noqa: BLE001
        note("CPUs not read", error)
    try:
        layout = manager._parse_layout(exp_path, run_path)
        if layout is None:
            conversion.notes.append("layout not read: the files state none")
            return None
        layout = complete_decompositions(manager.application, layout, exp_path)
        conversion.key = manager.application.layout_key(layout)
        return layout.to_dict()
    except Exception as error:  # noqa: BLE001
        note("layout not read", error)
        return None


def _write_archive(archive: Path, partial: Path, record: dict, dropped: dict[int, str]) -> None:
    """Writes an archive again, to partial: the record first, then every member of it but those dropped."""
    with tarfile.open(archive) as old, tarfile.open(partial, "w:gz") as new:
        data = json.dumps(record, indent=2).encode()
        info = tarfile.TarInfo(RECORD_FILENAME)
        info.size = len(data)
        info.mtime = time.time()
        new.addfile(info, io.BytesIO(data))
        for member in old:
            if member.offset not in dropped:
                new.addfile(member, old.extractfile(member) if member.isreg() else None)


def _check_archive(partial: Path, record: dict, dest: Path) -> None:
    """Checks that an archive written again starts with its record, and extracts as access-profiling 1.0 extracts it.

    Raises:
        RuntimeError: If the first member is not the record.
        tarfile.FilterError: If a member cannot be extracted with the `data` filter.
    """
    with tarfile.open(partial) as tar:
        first = tar.next()
        member = tar.extractfile(first) if first is not None and first.name == RECORD_FILENAME else None
        if member is None or json.load(member) != record:
            raise RuntimeError(f"The archive written to {partial} does not start with its record.")
        tar.extractall(dest, filter="data")


def _back_up(archive: Path, backup_dir: Path) -> None:
    """Keeps an archive in the backup directory, as a hard link where the file system allows one."""
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / archive.name
    if target.exists():
        raise FileExistsError(f"{target} already exists: the archive was backed up before. Move it out of the way.")
    try:
        os.link(archive, target)
    except OSError:
        shutil.copy2(archive, target)


def convert_archive(
    manager: ProfilingManager,
    archive: Path,
    backup_dir: Path | None = None,
    dry_run: bool = False,
    without_layout: bool = False,
) -> Conversion:
    """Converts one archive that has no record to the format of access-profiling 1.0.

    An archive whose layout cannot be read is left as it is, unless without_layout is set: a manager of another
    application than the study's reads no layout of any of them, and converting them would record that application in
    the history of the study, which access-profiling then refuses to open with the right one.

    Args:
        manager (ProfilingManager): The manager of the study, which reads the experiment's files.
        archive (Path): The archive.
        backup_dir (Path | None): Where to keep the original archive. None keeps none.
        dry_run (bool): Whether to only read the archive, writing nothing.
        without_layout (bool): Whether to convert the archive even where its layout cannot be read, with a record
            that states none. It then extracts with access-profiling 1.0, but is not the experiment of any layout.

    Returns:
        Conversion: What converting the archive did, or would do.
    """
    name = archive.name[: -len(".tar.gz")]
    conversion = Conversion(name)
    with tempfile.TemporaryDirectory(prefix="convert_archives_") as tmp:
        old = Path(tmp) / "old"
        dropped: dict[int, str] = {}
        try:
            with tarfile.open(archive) as tar:
                tar.extractall(old, filter=_dropping(dropped))
        except _UNREADABLE as error:
            conversion.action = "unreadable"
            conversion.notes.append(f"archive not read: {type(error).__name__}: {error}")
            return conversion
        conversion.dropped = list(dropped.values())
        layout = _read_experiment(manager, conversion, old, archive.name)
        # An experiment whose layout cannot be told is identified by nothing, as one added by hand is.
        record = {
            "version": RECORD_VERSION,
            "path": name,
            "run_path": None,
            "complete": False,
            "layout": layout,
            "changes": {} if layout is not None else None,
            "labels": {},
            "ncpus": conversion.ncpus,
        }
        if layout is None and not without_layout:
            conversion.action = "skipped"
            return conversion
        if dry_run:
            conversion.action = "would convert"
            return conversion
        partial = archive.with_name(f".{archive.name}.{os.getpid()}.tmp")
        try:
            _write_archive(archive, partial, record, dropped)
            _check_archive(partial, record, Path(tmp) / "new")
            if backup_dir is not None:
                _back_up(archive, backup_dir)
            partial.replace(archive)
        except BaseException:
            partial.unlink(missing_ok=True)
            raise
    conversion.action = "converted"
    return conversion


def _write_whole(path: Path, text: str) -> None:
    """Writes a file whole or not at all."""
    partial = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        partial.write_text(text)
        partial.replace(path)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise


def log_conversion(manager: ProfilingManager, names: list[str]) -> None:
    """Adds an entry naming the converted archives to the history of the study.

    The entry has what access-profiling writes for a call of a manager. It is written into the study file of the archive
    directory and, where there is one, into that of the working directory, so that the history of the working
    directory still begins with that of the archive directory, as a manager checks.

    Args:
        manager (ProfilingManager): The manager of the study.
        names (list[str]): The experiments whose archives were converted.
    """
    study = manager._read_study()
    study["history"].append(
        {
            "when": datetime.now(UTC).isoformat(timespec="seconds"),
            "call": HISTORY_CALL,
            "access_profiling_version": version("access-profiling"),
            "manager": type(manager).__name__,
            "application": {"class": type(manager.application).__name__, "name": manager.application.name},
            "control": None,
            "engine": {},
            "experiments": names,
        }
    )
    text = json.dumps(study, indent=2, default=str) + "\n"
    for directory in (manager.work_dir, manager.archive_dir):
        if directory == manager.archive_dir or (directory / STUDY_FILENAME).is_file():
            _write_whole(directory / STUDY_FILENAME, text)


def _warn_shared_layouts(manager: ProfilingManager, conversions: list[Conversion]) -> None:
    """Warns of experiments that ran the same layout: a study takes only one of them as the experiment of a layout."""
    names: dict[str, list[str]] = {}
    converted = {conversion.name for conversion in conversions}
    for name, experiment in manager.experiments.items():
        if name not in converted and experiment.changes is not None and experiment.layout_given:
            names.setdefault(manager.layout_key(name), []).append(name)
    for conversion in conversions:
        if conversion.key is not None:
            names.setdefault(conversion.key, []).append(conversion.name)
    for key, sharing in names.items():
        if len(sharing) > 1:
            logger.warning(
                f"{', '.join(sharing)} ran the same layout, {key}. plan_scaling_experiments takes one of them as the "
                "experiment of that layout."
            )


def _check_converted(manager: ProfilingManager, conversions: list[Conversion]) -> None:
    """Checks that a new manager of the study reads the converted archives with the layouts their records state.

    Raises:
        RuntimeError: If it does not.
    """
    fresh = type(manager)(manager.work_dir, manager.archive_dir, manager.application)
    wrong = [
        conversion.name
        for conversion in conversions
        if conversion.name not in fresh.experiments or fresh.layout_key(conversion.name) != conversion.key
    ]
    if wrong:
        raise RuntimeError(f"A new manager of the study does not read the converted archives of {wrong} as written.")


def convert_archives(
    manager: ProfilingManager,
    backup_dir: Path | str | None = None,
    no_backup: bool = False,
    dry_run: bool = False,
    only: Iterable[str] | None = None,
    without_layout: bool = False,
) -> pd.DataFrame:
    """Converts the archives of a study that have no record to the format of access-profiling 1.0.

    Archives that hold a record already, as those access-profiling 1.0 wrote or this function converted do, are left
    as they are, as are those that cannot be read and, unless without_layout is set, those whose layout cannot be read
    (see convert_archive).

    Args:
        manager (ProfilingManager): The manager of the study, built with the study's application and directories.
        backup_dir (Path | str | None): Where to keep the original archives. None (the default) keeps them in
            `BACKUP_DIRNAME` in the archive directory.
        no_backup (bool): Whether to keep no copy of the original archives. Defaults to False.
        dry_run (bool): Whether to only read the archives and say what converting them would do, writing nothing.
            Defaults to False.
        only (Iterable[str] | None): The names of the experiments whose archives to convert. None (the default)
            converts every archive that has no record.
        without_layout (bool): Whether to convert the archives whose layout cannot be read too, with a record that
            states none. Defaults to False.

    Returns:
        pd.DataFrame: What was done, or would be done, to each archive that had no record: the CPUs, the key of the
            layout, the members left out and what could not be read.
    """
    if not version("access-profiling").startswith("1."):
        logger.warning(
            f"This script was written for access-profiling 1.0, and access-profiling {version('access-profiling')} is "
            "installed."
        )
    backup = None if no_backup else Path(backup_dir) if backup_dir is not None else manager.archive_dir / BACKUP_DIRNAME
    wanted = None if only is None else set(only)
    archives = sorted(path for path in manager.archive_dir.glob("*.tar.gz") if path.is_file())
    if wanted is not None:
        missing = wanted - {archive.name[: -len(".tar.gz")] for archive in archives}
        if missing:
            raise ValueError(f"The archive directory {manager.archive_dir} has no archive of {sorted(missing)}.")
        archives = [archive for archive in archives if archive.name[: -len(".tar.gz")] in wanted]

    conversions: list[Conversion] = []
    try:
        for archive in archives:
            try:
                if has_record(archive):
                    logger.info(f"{archive.name} holds a record already. Leaving it as it is.")
                    continue
            except (tarfile.TarError, EOFError, OSError) as error:
                logger.warning(f"Skipping {archive.name}, which cannot be read: {error}")
                continue
            logger.info(f"{'Reading' if dry_run else 'Converting'} {archive.name}.")
            conversion = convert_archive(manager, archive, backup, dry_run, without_layout)
            if conversion.action == "skipped":
                logger.warning(
                    f"Leaving {archive.name} as it is: its layout cannot be read. Converting it anyway "
                    "(without_layout, or --without-layout) gives it a record that states no layout: it then extracts "
                    "with access-profiling 1.0, but is not the experiment of any layout."
                )
            elif conversion.action == "unreadable":
                logger.warning(
                    f"Leaving {archive.name} as it is: it cannot be read to its end. The file is damaged, or an "
                    "archiving with an earlier version of access-profiling was stopped part way."
                )
            conversions.append(conversion)
    finally:
        # Whatever was converted before an error is in the history too.
        converted = [conversion for conversion in conversions if conversion.action == "converted"]
        if converted:
            log_conversion(manager, [conversion.name for conversion in converted])

    _warn_shared_layouts(manager, conversions)
    if converted:
        _check_converted(manager, converted)
    return pd.DataFrame(
        {
            "experiment": [conversion.name for conversion in conversions],
            "action": [conversion.action for conversion in conversions],
            "ncpus": [conversion.ncpus for conversion in conversions],
            "layout": [conversion.key for conversion in conversions],
            "left out": ["; ".join(conversion.dropped) for conversion in conversions],
            "not read": ["; ".join(conversion.notes) for conversion in conversions],
        }
    ).astype({"ncpus": "Int64"})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Convert the archives of a scaling study made with access-profiling 0.1 or 0.2 to the format of "
        "access-profiling 1.0.",
        epilog="The studies are those of the notebooks of this repository, named by the path of their notebook without "
        "its extension. --list lists them.",
    )
    parser.add_argument("study", nargs="?", metavar="STUDY", help="the study whose archives to convert")
    parser.add_argument("--list", action="store_true", help="list the studies and their directories, and exit")
    parser.add_argument("--work-dir", type=Path, help="the working directory, if not the notebook's")
    parser.add_argument("--archive-dir", type=Path, help="the archive directory, if not the notebook's")
    backup = parser.add_mutually_exclusive_group()
    backup.add_argument(
        "--backup-dir", type=Path, help=f"where to keep the original archives (default: ARCHIVE_DIR/{BACKUP_DIRNAME})"
    )
    backup.add_argument("--no-backup", action="store_true", help="keep no copy of the original archives")
    parser.add_argument("--only", nargs="+", metavar="NAME", help="convert the archives of these experiments only")
    parser.add_argument(
        "--without-layout",
        action="store_true",
        help="convert the archives whose layout cannot be read too, with a record that states none",
    )
    parser.add_argument("-n", "--dry-run", action="store_true", help="say what would be done, and write nothing")
    parser.add_argument("-v", "--verbose", action="store_true", help="say what access-profiling does too")
    args = parser.parse_args(argv)

    logging.basicConfig(format="%(levelname)s: %(message)s", level=logging.INFO if args.verbose else logging.WARNING)
    logger.setLevel(logging.INFO)

    if args.list:
        for name, study in STUDIES.items():
            print(f"{name}\n    work:    {study.work_dir}\n    archive: {study.archive_dir}")
        return 0
    if args.study is None:
        parser.error("name the study whose archives to convert, or pass --list")
    study = STUDIES.get(args.study.removesuffix(".ipynb"))
    if study is None:
        parser.error(f"unknown study {args.study!r}: pass --list to list them")

    archive_dir = args.archive_dir or Path(study.archive_dir)
    if not archive_dir.is_dir():
        parser.error(f"the archive directory {archive_dir} does not exist")
    manager = study.manager(args.work_dir or study.work_dir, archive_dir, study.application)
    table = convert_archives(
        manager, args.backup_dir, args.no_backup, args.dry_run, args.only, without_layout=args.without_layout
    )
    if table.empty:
        print(f"No archive of {archive_dir} needs converting.")
        return 0
    with pd.option_context("display.max_rows", None, "display.max_colwidth", None, "display.width", None):
        print(table.to_string(index=False, na_rep="-"))
    actions = table["action"].value_counts()
    if args.dry_run:
        summary = [f"Dry run, nothing was written. {actions.get('would convert', 0)} archive(s) would be converted."]
    else:
        summary = [f"{actions.get('converted', 0)} archive(s) converted."]
        if actions.get("converted", 0):
            backup_dir = args.backup_dir or archive_dir / BACKUP_DIRNAME
            summary.append(
                "No copy of the originals was kept." if args.no_backup else f"Originals kept in {backup_dir}."
            )
    if actions.get("skipped", 0):
        summary.append(
            f"{actions['skipped']} left as they are, since their layout cannot be read: --without-layout converts them."
        )
    if actions.get("unreadable", 0):
        summary.append(f"{actions['unreadable']} left as they are, since they cannot be read.")
    print("\n" + " ".join(summary))
    return 0


if __name__ == "__main__":
    sys.exit(main())
