"""Checks for scripts/make_pipeline_nb.py -> notebooks/pipeline.ipynb (no Colab, no data)."""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "make_pipeline_nb.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("make_pipeline_nb", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # main() is guarded, so this only defines names
    return mod


@pytest.fixture(scope="module")
def notebook(tmp_path_factory):
    out = tmp_path_factory.mktemp("nb") / "pipeline.ipynb"
    res = subprocess.run([sys.executable, str(SCRIPT), "--out", str(out)],
                         capture_output=True, text=True, timeout=60)
    assert res.returncode == 0, res.stderr
    return json.loads(out.read_text(encoding="utf-8"))


def _source(cell):
    src = cell["source"]
    return "".join(src) if isinstance(src, list) else src


def _writefile_name(cell):
    first = _source(cell).splitlines()[0]
    return first.split("/")[-1] if first.startswith("%%writefile") else None


def test_notebook_parses_and_is_valid_nbformat(notebook):
    nbformat = pytest.importorskip("nbformat")
    nbformat.validate(nbformat.from_dict(notebook))


def test_writefile_cell_for_every_listed_source_file(notebook):
    mod = _load_script()
    written = {_writefile_name(c) for c in notebook["cells"] if c["cell_type"] == "code"}
    for name in mod.FILES:
        assert name in written, f"missing writefile cell for {name}"
        assert (ROOT / "src" / "camera2d" / name).exists()


def test_layout_py_is_embedded(notebook):
    written = {_writefile_name(c) for c in notebook["cells"] if c["cell_type"] == "code"}
    assert "layout.py" in written


def test_config_cell_defines_scenes(notebook):
    configs = [c for c in notebook["cells"] if c["cell_type"] == "code" and "SCENES = {" in _source(c)]
    assert len(configs) == 1
    assert "def run(" in _source(configs[0]) and "def done(" in _source(configs[0])


def test_every_code_cell_compiles_without_magics(notebook):
    for i, cell in enumerate(notebook["cells"]):
        if cell["cell_type"] != "code":
            continue
        src = _source(cell)
        if src.startswith("%%"):
            continue
        body = "\n".join(line for line in src.splitlines() if not line.startswith(("!", "%")))
        compile(body, f"cell{i}", "exec")


def test_step_cells_are_short(notebook):
    steps = [c for c in notebook["cells"] if c["cell_type"] == "code" and _source(c).startswith("# Step")]
    assert len(steps) >= 5
    for c in steps:
        assert len(_source(c).splitlines()) <= 15, _source(c).splitlines()[0]


def test_non_writefile_cell_count_within_limit(notebook):
    mod = _load_script()
    counted = [c for c in notebook["cells"] if _writefile_name(c) is None]
    assert len(counted) <= mod.MAX_CELLS
