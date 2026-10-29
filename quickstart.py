#!/usr/bin/env python3
"""One-command setup for the BRSR Greenwashing Risk Score project.

    python3 quickstart.py              set up once, then open the GRS Explorer on the committed results
    python3 quickstart.py --pipeline   also rebuild everything from the NSE filings (hours; ~2 GB download)
    python3 quickstart.py --rebuild    re-run stages 03, 05-09 on data you already rebuilt once
    python3 quickstart.py --test       install test tools and run the full test suite
    python3 quickstart.py --setup-only just create .venv and install dependencies

Safe to run again: the virtual environment and installed packages are reused, and
stage 01 skips filings it has already downloaded. Uses only the standard library, so
any Python >= 3.8 can launch it; the project itself runs on Python 3.11+ (3.13
recommended), which it finds on your PATH or installs through `uv` if available.
"""
import argparse
import hashlib
import os
import platform
import shutil
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
VENV = ROOT / ".venv"
IS_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")
MIN_PY = (3, 11)
PREFERRED_PY = "3.13"

# (script, extra args, what it does, rough time on a laptop)
PIPELINE = [
    ("01_download_xbrl.py", [], "download the NSE BRSR filing index + 4,723 XBRL filings", "20-40 min"),
    ("02_parse_xbrl.py", [], "parse XBRL into facts and narrative text", "5-10 min"),
    ("03_kpi_panel.py", [], "build the unit-normalised KPI panel", "1 min"),
    ("04_text_features.py", [], "ClimateBERT sentence tagging + embeddings (CPU)", "1-3 h"),
    ("05_consistency_verification.py", [], "cross-year similarity, boilerplate, claim checks", "2 min"),
    ("06_build_dataset.py", [], "TALK / WALK / GAP and labels", "<1 min"),
    ("07_statistics.py", [], "statistics, regressions, figures F01-F08", "2-5 min"),
    ("08_model_xai.py", [], "XGBoost GRS model, SHAP audit, figures F09-F14", "10-20 min"),
    ("08b_robustness.py", [], "robustness checks", "5 min"),
    ("09_agentic_pipeline.py", ["--top", "5", "--mode", "offline"], "example auditor memos", "<1 min"),
]
REBUILD_FROM = "03_kpi_panel.py"
REBUILD_SKIP = {"04_text_features.py"}  # text features don't depend on the KPI panel

REQUIRED_DATA = ["data/processed/grs_scores.parquet", "data/processed/shap_values.parquet",
                 "data/processed/kpi_panel.parquet", "data/processed/analysis_dataset.parquet",
                 "data/interim/sentences.parquet",
                 "models/grs_xgb.json", "outputs/model_metrics.json"]


# ---------------------------------------------------------------- output helpers
def say(msg):
    print(f"\n\033[1m==> {msg}\033[0m" if sys.stdout.isatty() else f"\n==> {msg}", flush=True)


def info(msg):
    print(f"    {msg}", flush=True)


def fail(msg, hint=None):
    print(f"\nERROR: {msg}", file=sys.stderr)
    if hint:
        print(f"\n{hint}", file=sys.stderr)
    sys.exit(1)


def run(cmd, attempts=1, **kw):
    """Run a command, echoing it; retry `attempts` times (downloads can drop mid-stream), then fail loudly."""
    for i in range(1, attempts + 1):
        info("$ " + " ".join(str(c) for c in cmd))
        r = subprocess.run([str(c) for c in cmd], **kw)
        if r.returncode == 0:
            return r
        if i < attempts:
            info(f"failed (exit {r.returncode}) — retrying in {5 * i}s ({i}/{attempts - 1})")
            time.sleep(5 * i)
    fail(f"command failed (exit {r.returncode}): {' '.join(str(c) for c in cmd)}",
         "If this was a network error, just run the same command again — finished steps are skipped.")


# ---------------------------------------------------------------- python + venv
def py_version(exe):
    try:
        out = subprocess.run([str(exe), "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                             capture_output=True, text=True, timeout=30)
        major, minor = out.stdout.strip().split(".")
        return int(major), int(minor)
    except Exception:
        return None


def find_uv():
    if os.environ.get("QUICKSTART_NO_UV"):  # force the plain venv + pip path
        return None
    for cand in [shutil.which("uv"), Path.home() / ".local/bin/uv", Path.home() / ".cargo/bin/uv",
                 Path.home() / ".local/bin/uv.exe"]:
        if cand and Path(cand).exists():
            return str(cand)
    return None


def find_python():
    """Command (as an argv list) for a Python >= 3.11: this interpreter, else the newest on PATH."""
    if sys.version_info[:2] >= MIN_PY:
        return [sys.executable]
    names = ["python3.13", "python3.12", "python3.11", "python3", "python"]
    if IS_WIN:
        launcher = shutil.which("py")
        for v in ("3.13", "3.12", "3.11"):
            if launcher and py_version_launcher(launcher, v):
                return [launcher, f"-{v}"]
    for n in names:
        exe = shutil.which(n)
        if exe and (py_version(exe) or (0, 0)) >= MIN_PY:
            return [exe]
    return None


def py_version_launcher(launcher, v):
    try:
        return subprocess.run([launcher, f"-{v}", "-c", "pass"], capture_output=True, timeout=30).returncode == 0
    except Exception:
        return False


def offer_uv_install(assume_yes):
    say("No Python 3.11+ and no `uv` found")
    info("`uv` (https://docs.astral.sh/uv/) installs Python 3.13 and all packages for you, without admin rights.")
    if not assume_yes:
        if not sys.stdin.isatty():
            return None
        if input("    Install uv now? [y/N] ").strip().lower() not in ("y", "yes"):
            return None
    if IS_WIN:
        run(["powershell", "-ExecutionPolicy", "ByPass", "-c", "irm https://astral.sh/uv/install.ps1 | iex"])
    else:
        run(["sh", "-c", "curl -LsSf https://astral.sh/uv/install.sh | sh"])
    return find_uv()


def ensure_venv(assume_yes):
    if VENV_PY.exists() and (py_version(VENV_PY) or (0, 0)) >= MIN_PY:
        v = py_version(VENV_PY)
        info(f"Reusing .venv (Python {v[0]}.{v[1]})")
        return
    if VENV.exists():
        info(".venv exists but has no usable Python >= 3.11 — recreating it")
        shutil.rmtree(VENV)
    uv = find_uv()
    py = None if uv else find_python()
    if not uv and not py:
        uv = offer_uv_install(assume_yes)
        if not uv:
            fail("Python 3.11 or newer is required.",
                 "Install one of:\n  * uv (recommended):  curl -LsSf https://astral.sh/uv/install.sh | sh\n"
                 "  * Python 3.13:        https://www.python.org/downloads/\n"
                 "then run `python3 quickstart.py` again.")
    say("Creating virtual environment .venv")
    if uv:
        run([uv, "venv", "--python", PREFERRED_PY, str(VENV)], cwd=ROOT)
    else:
        run(py + ["-m", "venv", str(VENV)], cwd=ROOT)


def req_files(name):
    """The requirements file plus everything it -r includes (for change detection)."""
    out, todo = [], [ROOT / name]
    while todo:
        f = todo.pop()
        out.append(f)
        for line in f.read_text().splitlines():
            if line.strip().startswith("-r "):
                todo.append((f.parent / line.strip()[3:].strip()).resolve())
    return out


def install(name):
    """pip-install a requirements file once; re-install only when the file (or its includes) changed."""
    digest = hashlib.sha1(b"".join(p.read_bytes() for p in sorted(req_files(name)))).hexdigest()[:12]
    stamp = VENV / f".installed-{name}-{digest}"
    if stamp.exists():
        info(f"{name}: already installed")
        return
    say(f"Installing {name}")
    uv = find_uv()
    if uv:
        run([uv, "pip", "install", "--python", str(VENV_PY), "-r", str(ROOT / name)], attempts=3, cwd=ROOT)
    else:
        run([VENV_PY, "-m", "ensurepip", "--upgrade"], cwd=ROOT, stdout=subprocess.DEVNULL)
        run([VENV_PY, "-m", "pip", "install", "--disable-pip-version-check", "-r", str(ROOT / name)], attempts=3, cwd=ROOT)
    for old in VENV.glob(f".installed-{name}-*"):
        old.unlink()
    stamp.touch()


def ask(question, assume_yes):
    """Yes/no for actions outside the repo (installing system software): never assumed without a tty or --yes."""
    if assume_yes:
        return True
    if not sys.stdin.isatty():
        return False
    return input(f"    {question} [Y/n] ").strip().lower() in ("", "y", "yes")


def try_import(modules):
    return subprocess.run([str(VENV_PY), "-c", "import " + ", ".join(modules)], capture_output=True, text=True)


def check_imports(modules, assume_yes=False):
    r = try_import(modules)
    if r.returncode == 0:
        return
    if "libomp" in r.stderr and sys.platform == "darwin":
        # XGBoost's macOS wheels link against OpenMP but don't ship it (Anaconda Pythons happen to bundle it)
        brew = shutil.which("brew") or next((b for b in ("/opt/homebrew/bin/brew", "/usr/local/bin/brew") if Path(b).exists()), None)
        say("XGBoost needs the OpenMP runtime (libomp), which isn't installed")
        if brew and ask("Install it now with Homebrew (`brew install libomp`)?", assume_yes):
            run([brew, "install", "libomp"])
            r = try_import(modules)
            if r.returncode == 0:
                info("libomp installed — imports OK")
                return
        fail("XGBoost could not load libomp.",
             "Install it with Homebrew:  brew install libomp   (https://brew.sh if you don't have Homebrew)\n"
             "then run `python3 quickstart.py` again.")
    hint = ("XGBoost needs the OpenMP runtime: sudo apt-get install libgomp1 (Debian/Ubuntu), then run again."
            if "libgomp" in r.stderr else None)
    fail("installed packages failed to import:\n" + r.stderr.strip()[-1500:], hint)


# ---------------------------------------------------------------- pipeline
def run_stages(stages, env):
    t_all = time.time()
    for i, (script, args, what, eta) in enumerate(stages, 1):
        say(f"[{i}/{len(stages)}] {script} — {what} (≈{eta})")
        t0 = time.time()
        run([VENV_PY, ROOT / "src" / script] + args, cwd=ROOT, env=env)
        info(f"done in {time.time() - t0:.0f}s")
    say(f"Pipeline finished in {(time.time() - t_all) / 60:.1f} min")


def pipeline_env():
    env = dict(os.environ)
    env.setdefault("HF_HOME", str(ROOT / "models" / "hf"))
    env.setdefault("TOKENIZERS_PARALLELISM", "false")
    env.setdefault("PYTHONUNBUFFERED", "1")
    return env


def confirm(question, assume_yes):
    if assume_yes or not sys.stdin.isatty():
        return True
    return input(f"    {question} [Y/n] ").strip().lower() in ("", "y", "yes")


# ---------------------------------------------------------------- explorer
def wait_for(url, seconds):
    deadline = time.time() + seconds
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                if r.status == 200:
                    return True
        except Exception:
            time.sleep(1)
    return False


def launch_explorer(port, open_browser):
    missing = [p for p in REQUIRED_DATA if not (ROOT / p).exists()]
    if missing:
        fail("results are missing: " + ", ".join(missing),
             "Rebuild them with:  python3 quickstart.py --pipeline")
    url = f"http://127.0.0.1:{port}"
    say(f"Starting GRS Explorer on {url}")
    code = ("import sys; sys.path.insert(0, 'grs-explorer'); from app import app; "
            f"app.run(host='127.0.0.1', port={port}, debug=False, use_reloader=False)")
    proc = subprocess.Popen([str(VENV_PY), "-c", code], cwd=ROOT)
    try:
        if not wait_for(f"{url}/api/coverage", 120):
            proc.terminate()
            fail("the explorer did not start within 2 minutes (see the log above).",
                 f"Is port {port} already in use? Try:  python3 quickstart.py --port {port + 1}")
        print(f"\n    GRS Explorer is running:  {url}\n    Press Ctrl+C to stop.\n", flush=True)
        if open_browser:
            webbrowser.open(url)
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
        print("\nStopped.")


# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(description="Set up and run the BRSR Greenwashing Risk Score project.",
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__.split("\n\n")[1])
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--pipeline", action="store_true", help="rebuild all data from NSE, then open the explorer")
    mode.add_argument("--rebuild", action="store_true", help="re-run stages 03, 05-09 on existing interim data")
    mode.add_argument("--test", action="store_true", help="install test tools and run the test suite")
    mode.add_argument("--setup-only", action="store_true", help="only create .venv and install dependencies")
    ap.add_argument("--port", type=int, default=int(os.environ.get("PORT", 5050)), help="explorer port (default 5050)")
    ap.add_argument("--no-browser", action="store_true", help="don't open a browser tab")
    ap.add_argument("--yes", "-y", action="store_true", help="answer yes to prompts (non-interactive use)")
    a = ap.parse_args()

    print(f"BRSR GRS quickstart · {platform.system()} {platform.machine()} · repo {ROOT}")
    ensure_venv(a.yes)
    install("requirements.txt")

    if a.pipeline or a.rebuild:
        install("requirements-pipeline.txt")
        check_imports(["pandas", "xgboost", "shap", "torch", "transformers", "statsmodels", "lxml"], a.yes)
        if a.pipeline:
            stages = PIPELINE
            say("Full rebuild: downloads ~2 GB (filings + ClimateBERT models) and takes a few hours")
        else:
            if not (ROOT / "data" / "interim" / "facts.parquet").exists():
                fail("--rebuild needs data/interim from a previous full run.",
                     "Run the full pipeline once:  python3 quickstart.py --pipeline")
            start = [s[0] for s in PIPELINE].index(REBUILD_FROM)
            stages = [s for s in PIPELINE[start:] if s[0] not in REBUILD_SKIP]
            say("Rebuild: re-running " + ", ".join(s[0].split("_")[0] for s in stages))
        info("Existing results in data/processed, outputs/ and models/grs_xgb.json will be overwritten.")
        if not confirm("Continue?", a.yes):
            fail("cancelled")
        run_stages(stages, pipeline_env())
    else:
        check_imports(["flask", "pandas", "pyarrow", "xgboost", "pydantic"], a.yes)

    if a.setup_only:
        say("Setup complete")
        info("Start the explorer any time with:  python3 quickstart.py")
        return

    if a.test:
        install("requirements-dev.txt")
        say("Installing the headless browser for UI tests")
        run([VENV_PY, "-m", "playwright", "install", "chromium"], attempts=3, cwd=ROOT)
        say("Running the test suite")
        r = subprocess.run([str(VENV_PY), "-m", "pytest", "-q"], cwd=ROOT / "grs-explorer")
        sys.exit(r.returncode)

    launch_explorer(a.port, open_browser=not a.no_browser)


if __name__ == "__main__":
    main()
