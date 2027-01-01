"""Build both wheels offline and test the optional package in a disposable environment."""
import argparse
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile
import venv
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import release as privacy


def verify(tmp, out=None):
    inputs = privacy.source(check_preview=True)
    env = dict(os.environ, PIP_NO_INDEX="1", PIP_DISABLE_PIP_VERSION_CHECK="1",
               PIP_CONFIG_FILE=os.devnull, PYTHONDONTWRITEBYTECODE="1")
    for name in ("PYTHONPATH", "PYTHONHOME", "WARPBEAM_TOKEN"):
        env.pop(name, None)

    def run(command, cwd=tmp):
        subprocess.run(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL, check=True, timeout=120)

    wheels = []
    for project, package in ((ROOT, "src/warpbeam"), (HERE, "warpbeam_management")):
        tree = tmp / Path(package).name
        tree.mkdir()
        for source in (project / "pyproject.toml", ROOT / "LICENSE", project / "README.md"):
            shutil.copyfile(source, tree / source.name)
        if project == ROOT:
            shutil.copyfile(ROOT / "PYPI.md", tree / "PYPI.md")
        src = project / package
        for file in inputs:
            if file.is_relative_to(src) and file.suffix in (".py", ".json", ".typed"):
                dest = tree / file.relative_to(project)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(file, dest)
        run([sys.executable, "-IBc", "import setuptools.build_meta as b; b.build_wheel('dist')"], tree)
        wheel, = (tree / "dist").glob("*.whl")
        privacy.archive(wheel.name, wheel.read_bytes())
        with zipfile.ZipFile(wheel) as z:
            if not all(name.startswith(Path(package).name + "/") or ".dist-info/" in name
                       for name in z.namelist()):
                raise RuntimeError("unexpected wheel contents")
            licenses = [name for name in z.namelist() if name.endswith(".dist-info/licenses/LICENSE")]
            if len(licenses) != 1 or z.read(licenses[0]) != (ROOT / "LICENSE").read_bytes():
                raise RuntimeError(f"missing or incorrect license in {wheel.name}")
        wheels.append(wheel)

    target = tmp / "env"
    venv.EnvBuilder(with_pip=False).create(target)
    scripts = target / ("Scripts" if os.name == "nt" else "bin")
    python = scripts / ("python.exe" if os.name == "nt" else "python")
    cli = scripts / ("warpbeam-management.exe" if os.name == "nt" else "warpbeam-management")

    def install(wheel):
        run([sys.executable, "-Im", "pip", "--python", python, "install", "--no-index", wheel])

    install(wheels[0])
    run([python, "-IBc", "from warpbeam import WarpBeam; import importlib.util as u; "
         "assert u.find_spec('warpbeam_management') is None"])
    install(wheels[1])
    recovery = scripts / ("warpbeam-recovery.exe" if os.name == "nt" else "warpbeam-recovery")
    advisor = scripts / ("warpbeam-advisor.exe" if os.name == "nt" else "warpbeam-advisor")
    analysis = scripts / ("warpbeam-analysis.exe" if os.name == "nt" else "warpbeam-analysis")
    lineage = scripts / ("warpbeam-lineage.exe" if os.name == "nt" else "warpbeam-lineage")
    maintenance = scripts / ("warpbeam-maintenance.exe" if os.name == "nt" else "warpbeam-maintenance")
    run([maintenance, "--help"])
    run([lineage, "--help"])
    run([analysis, "--help"])
    run([advisor, "--help"])
    run([recovery, "--help"])
    run([cli, "--catalog", tmp / "trial.db", "init"])
    run([python, "-IB", "-m", "unittest", "discover", "-s", HERE / "tests", "-v"])
    run([sys.executable, "-Im", "pip", "--python", python, "uninstall", "-y", "warpbeam-management"])
    run([python, "-IBc", "from warpbeam import WarpBeam; import importlib.util as u; "
         "assert u.find_spec('warpbeam_management') is None"])
    if not (tmp / "trial.db").is_file():
        raise RuntimeError("catalog removed by uninstall")
    if out is not None:
        out.mkdir(mode=0o700)
        for wheel in wheels:
            shutil.copyfile(wheel, out / wheel.name)
    print("OK: offline core and companion install, command, tests and removal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, help="copy tested offline wheels to a new directory")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        verify(Path(folder), args.out)
