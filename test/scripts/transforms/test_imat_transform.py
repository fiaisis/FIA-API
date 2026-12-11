"""Test Case for IMAT transforms"""

import ast
from unittest.mock import Mock, patch

import pytest

from fia_api.scripts.pre_script import PreScript
from fia_api.scripts.transforms.imat_transforms import IMATTransform, _ngem_output_path, script_is_ngem

SCRIPT = """
FILTERS = {f.__name__: f for f in load_filter_packages()}
RECON_DEFAULT_SETTINGS = {'algorithm': 'FBP_CUDA', 'filter_name': 'ram-lak', 'cor': 1, 'tilt': 0}
DEBUG = False
DEBUG_DIR = Path("/output/debug")


# To be edited by us for the script
runno = 112345
dataset_path = Path("/home/ubuntu/large")
ngem_path = "/path/to/ngem"
ngem = False
recon = False
output = "/output"
volume_asset = True
volume_asset_ref = "ffc0794d9c050c898d9169355b579f661f8f6a2c"
"""

# The nGEM parameters are assigned inside the `if ngem:` block of the real script, as are the calls which use them.
NGEM_SCRIPT = """
ngem = False
recon = False
output = "/output"
ngem_path = "/path/to/ngem"

if ngem:
    start_tof = 20000  # start of the ToF range
    end_tof = 85000  # end of the ToF range
    bin_width = 10  # TOF bin width in us
    L = 56.4  # moderator to detector distance

    ws = LoadNGEM(Filename=file_list, BinWidth=bin_width, MinToF=start_tof, MaxToF=end_tof, PreserveEvents=False)
    MoveInstrumentComponent(ws, "source", X=0, Y=0, Z=-(pos[2] + L))
elif recon:
    reconstruct_tomo(dataset)
"""

NGEM_TOF_LINES = [
    "    start_tof = 20000  # start of the ToF range",
    "    end_tof = 85000  # end of the ToF range",
    "    bin_width = 10  # TOF bin width in us",
    "    L = 56.4  # moderator to detector distance",
]


def apply_to(script_value, job_inputs):
    """
    Apply the IMAT transform to a script and return the result.

    :param script_value: The script text to transform.
    :param job_inputs: The inputs of the job to transform for.
    :return: The transformed script text.
    """
    job = Mock()
    job.id = "job_test"
    job.inputs = job_inputs
    script = PreScript(value=script_value)
    with patch("fia_api.scripts.transforms.imat_transforms.DEV_MODE", False):
        IMATTransform().apply(script, job)
    return script.value


def test_imat_transform_sets_ngem_tof_parameters():
    """Test the reduction parameters from the specification replace the ones the script ships with"""
    inputs = {"ngem": "true", "start_tof": 15000, "end_tof": 90000, "bin_width": 5, "L": 58.25}

    result = apply_to(NGEM_SCRIPT.strip(), inputs)

    for line in [
        "    start_tof = 15000  # start of the ToF range",
        "    end_tof = 90000  # end of the ToF range",
        "    bin_width = 5  # TOF bin width in us",
        "    L = 58.25  # moderator to detector distance",
    ]:
        assert line in result.splitlines()
    # The lines using the parameters, and the rest of the script, are left as the reduction ships them.
    assert "    ws = LoadNGEM(Filename=file_list, BinWidth=bin_width, MinToF=start_tof" in result
    assert 'MoveInstrumentComponent(ws, "source", X=0, Y=0, Z=-(pos[2] + L))' in result
    ast.parse(result)


def test_imat_transform_keeps_shipped_values_without_inputs():
    """Test a job without the reduction inputs keeps the values the script ships with, as a rerun does"""
    result = apply_to(NGEM_SCRIPT.strip(), {"ngem": "true"})

    for line in NGEM_TOF_LINES:
        assert line in result.splitlines()


def test_imat_transform_leaves_lines_which_only_mention_a_parameter_alone():
    """Test lines which end in one of the parameter names, or only use it, are not rewritten"""
    script = """ngem = True
TOTAL = 3
Label = 'frame'
Lab = 4
    ws = LoadNGEM(BinWidth=bin_width, MinToF=start_tof, MaxToF=end_tof)"""
    inputs = {"ngem": "true", "start_tof": 1, "end_tof": 2, "bin_width": 3, "L": 4}

    result = apply_to(script, inputs)

    for line in [
        "TOTAL = 3",
        "Label = 'frame'",
        "Lab = 4",
        "    ws = LoadNGEM(BinWidth=bin_width, MinToF=start_tof, MaxToF=end_tof)",
    ]:
        assert line in result.splitlines()


def apply_transform_and_verify(job_inputs, expected_replacements, dev_mode=False):
    """Helper to apply transform and verify results against expected replacements in SCRIPT"""
    job = Mock()
    job.id = "job_test"
    job.inputs = job_inputs
    script = PreScript(value=SCRIPT.strip())
    with patch("fia_api.scripts.transforms.imat_transforms.DEV_MODE", dev_mode):
        IMATTransform().apply(script, job)

    expected_lines = SCRIPT.strip().splitlines()

    for old, new in expected_replacements.items():
        found = False
        for i, line in enumerate(expected_lines):
            if line.startswith(old):
                expected_lines[i] = new
                found = True
        if not found:
            # If not in SCRIPT but expected, it won't be in script.value either unless we add it
            pass

    assert script.value == "\n".join(expected_lines)


def test_imat_transform_all_inputs():
    """Test IMAT transform with all inputs provided"""
    inputs = {
        "runno": 99999,
        "images_dir": "/super/cool/path",
        "ngem_path": "/cycle/IMAT_2024_1/file.txt",
        "ngem": "true",
        "recon": "true",
        "volume_asset": "false",
    }
    replacements = {
        "runno =": "runno = 99999",
        "dataset_path =": 'dataset_path = "/super/cool/path"',
        "ngem_path =": 'ngem_path = "/cycle/IMAT_2024_1/file.txt"',
        "ngem =": "ngem = True",
        "recon =": "recon = True",
        "volume_asset =": "volume_asset = False",
        "output =": 'output = "/cycle/IMAT_24_1_nxs"',
    }
    apply_transform_and_verify(inputs, replacements, dev_mode=False)


def test_imat_transform_prefers_published_ngem_output_path():
    """Test IMAT transform uses the output folder run-detection published rather than deriving one"""
    inputs = {
        "ngem_path": "/ngem/nGEM-INES/DATA/IMAT_2026_01/IMAT00038896",
        "ngem_output_path": "/ngem/nGEM-INES/DATA/IMAT_26_1_nxs",
        "ngem": "true",
    }
    replacements = {
        "ngem_path =": 'ngem_path = "/ngem/nGEM-INES/DATA/IMAT_2026_01/IMAT00038896"',
        "ngem =": "ngem = True",
        "output =": 'output = "/ngem/nGEM-INES/DATA/IMAT_26_1_nxs"',
    }
    apply_transform_and_verify(inputs, replacements, dev_mode=False)


def test_imat_transform_dev_mode():
    """Test IMAT transform when DEV_MODE is True"""
    inputs = {
        "ngem_path": "/new/ngem/path/file.txt",
    }
    replacements = {
        "ngem_path =": 'ngem_path = "/new/ngem/path/file.txt"',
        "ngem =": "ngem = False",
        "recon =": "recon = False",
        "output =": 'output = "/output"',
    }
    apply_transform_and_verify(inputs, replacements, dev_mode=True)


def test_imat_transform_defaults():
    """Test IMAT transform with default/false values for booleans and missing optional inputs"""
    inputs = {
        "ngem": "false",
        "recon": "false",
    }
    replacements = {
        "ngem =": "ngem = False",
        "recon =": "recon = False",
        "output =": 'output = "/output"',
    }
    apply_transform_and_verify(inputs, replacements)


def test_imat_transform_missing_booleans():
    """Test IMAT transform when boolean inputs are missing, they should default to False in script"""
    inputs = {}
    replacements = {
        "ngem =": "ngem = False",
        "recon =": "recon = False",
        "output =": 'output = "/output"',
    }
    apply_transform_and_verify(inputs, replacements)


def test_imat_transform_partial_inputs():
    """Test IMAT transform with some inputs provided and some missing"""
    inputs = {
        "runno": 12345,
        "ngem": "true",
    }
    replacements = {
        "runno =": "runno = 12345",
        "ngem =": "ngem = True",
        "recon =": "recon = False",
        "output =": 'output = "/output"',
    }
    apply_transform_and_verify(inputs, replacements)


# The preview switch and the SHA the writer is fetched at ship two lines apart in `IMAT/reduce.py`. One is
# a job's to change, the other is not, and the second begins with the first one's name.
VOLUME_SCRIPT = """ngem = False
recon = True
output = "/output"

# Write the 3D preview asset for the web viewer, for reconstruction runs.
volume_asset = True

# Ref of IMAT/volume_asset.py to fetch.
volume_asset_ref = "ffc0794d9c050c898d9169355b579f661f8f6a2c"
VOLUME_ASSET_URL = "https://example.invalid/{ref}/IMAT/volume_asset.py"
"""

VOLUME_ASSET_REF_LINE = 'volume_asset_ref = "ffc0794d9c050c898d9169355b579f661f8f6a2c"'


def test_imat_transform_leaves_the_volume_asset_at_its_shipped_value():
    """Test a job with nothing to say about the preview does not switch it off, unlike the recon flag"""
    result = apply_to(VOLUME_SCRIPT, {})

    assert "volume_asset = True" in result.splitlines()
    assert "recon = False" in result.splitlines()


@pytest.mark.parametrize(
    ("value", "expected"),
    [("true", "volume_asset = True"), ("false", "volume_asset = False")],
)
def test_imat_transform_writes_the_volume_asset_input(value, expected):
    """Test the job input sets the preview switch, replacing the line the script ships rather than adding one"""
    result = apply_to(VOLUME_SCRIPT, {"volume_asset": value})

    assert expected in result.splitlines()
    assert result.count("volume_asset =") == 1


def test_imat_transform_switches_the_preview_on_when_the_script_ships_it_off():
    """Test the input can raise the switch as well as lower it, for a script saved with the preview off"""
    script = VOLUME_SCRIPT.replace("volume_asset = True", "volume_asset = False")

    assert "volume_asset = True" in apply_to(script, {"volume_asset": "true"}).splitlines()


@pytest.mark.parametrize("value", ["false", "yes", "True", "TRUE", "1", ""])
def test_imat_transform_reads_any_other_volume_asset_value_as_off(value):
    """Test only the string true switches the preview on, which is how the recon flag already reads its input"""
    assert "volume_asset = False" in apply_to(VOLUME_SCRIPT, {"volume_asset": value}).splitlines()


@pytest.mark.parametrize("inputs", [{}, {"volume_asset": "true"}, {"volume_asset": "false"}])
def test_imat_transform_never_rewrites_the_sha_the_writer_is_fetched_at(inputs):
    """Test setting the preview switch leaves the ref beside it, and the rest of the script, untouched"""
    result = apply_to(VOLUME_SCRIPT, inputs)

    assert VOLUME_ASSET_REF_LINE in result.splitlines()
    assert "example.invalid/{ref}/IMAT/volume_asset.py" in result
    ast.parse(result)


@pytest.mark.parametrize(
    "line",
    [
        "# volume_asset = True",
        "volume_asset = bool(os.environ.get('VOLUME_ASSET'))",
        "volume_asset_max_voxels = 5000000",
        "volume_asset_ref = 'main'",
        "save_volume_asset = True",
    ],
)
def test_imat_transform_leaves_lines_which_only_look_like_the_switch_alone(line):
    """Test a comment, a computed value, or a name starting with the switch's, is not rewritten by it"""
    assert line in apply_to(f"{line}\n", {"volume_asset": "false"}).splitlines()


def test_imat_transform_does_not_add_the_switch_to_a_script_without_it():
    """Test a script with no preview switch is left alone rather than given one it has no code to read"""
    result = apply_to('recon = True\nvolume_asset_ref = "main"\n', {"volume_asset": "true"})

    assert "volume_asset = True" not in result.splitlines()
    assert 'volume_asset_ref = "main"' in result.splitlines()


def test_imat_transform_keeps_the_shipped_writer_ref_without_the_input():
    """Test a job carrying no ref leaves the ref the script ships with, which is a known-good one"""
    assert VOLUME_ASSET_REF_LINE in apply_to(VOLUME_SCRIPT, {}).splitlines()


@pytest.mark.parametrize(
    "ref",
    [
        "ffc0794d9c050c898d9169355b579f661f8f6a2c",
        "main",
        "refs/tags/v1.2",
        "feature/imat_writer_fix-1",
    ],
)
def test_imat_transform_writes_the_writer_ref_from_the_job(ref):
    """Test the specification ref reaches the script as a quoted ref, for a SHA or any legal branch name"""
    result = apply_to(VOLUME_SCRIPT, {"volume_asset_ref": ref})

    assert f'volume_asset_ref = "{ref}"' in result.splitlines()
    assert result.count("volume_asset_ref =") == 1
    assert "volume_asset = True" in result.splitlines()


@pytest.mark.parametrize(
    "ref",
    [
        '"; import os; #',
        "sha with spaces",
        "main'",
        "",
        "-x",
        "x" * 65,
    ],
)
def test_imat_transform_refuses_a_writer_ref_that_could_end_the_line(ref):
    """Test a specification value which is not a plain ref leaves the shipped one alone rather than being quoted"""
    result = apply_to(VOLUME_SCRIPT, {"volume_asset_ref": ref})

    assert VOLUME_ASSET_REF_LINE in result.splitlines()
    ast.parse(result)


@pytest.mark.parametrize("ref", [20261210, None, True, ["main"]])
def test_imat_transform_ignores_a_writer_ref_that_is_not_a_string(ref):
    """Test a specification value of the wrong type cannot reach the script or raise during the transform"""
    assert VOLUME_ASSET_REF_LINE in apply_to(VOLUME_SCRIPT, {"volume_asset_ref": ref}).splitlines()


def test_imat_transform_writes_the_switch_and_the_ref_together():
    """Test both preview inputs apply in one pass, since the script reads the switch and the ref as a pair"""
    result = apply_to(VOLUME_SCRIPT, {"volume_asset": "false", "volume_asset_ref": "abc1234567"})

    assert "volume_asset = False" in result.splitlines()
    assert 'volume_asset_ref = "abc1234567"' in result.splitlines()
    ast.parse(result)


@pytest.mark.parametrize(
    ("ngem_run_path", "expected"),
    [
        ("/ngem/nGEM-INES/DATA/IMAT_2026_01/IMAT00038896", "/ngem/nGEM-INES/DATA/IMAT_26_1_nxs"),
        ("/ngem/nGEM-INES/DATA/IMAT_2026_04/IMAT00040389", "/ngem/nGEM-INES/DATA/IMAT_26_4_nxs"),
        # The raw folder pads the cycle number, the reduced folder leaves two digit cycles alone.
        ("/ngem/nGEM-INES/DATA/IMAT_2026_10/IMAT00040389", "/ngem/nGEM-INES/DATA/IMAT_26_10_nxs"),
        ("/cycle/IMAT_2024_1/file.txt", "/cycle/IMAT_24_1_nxs"),
    ],
)
def test_ngem_output_path(ngem_run_path, expected):
    """Test _ngem_output_path maps a raw nGEM run folder to the reduced data folder of its cycle"""
    assert _ngem_output_path(ngem_run_path) == expected


@pytest.mark.parametrize(
    ("script", "expected"),
    [
        ("ngem = True", True),
        ("recon = False\nngem = True\n", True),
        ('ngem = "true"', True),
        ("    ngem = True", True),
        ("ngem = False", False),
        ("recon = True", False),
        ("# ngem = True", False),
        ("ngem_paths = True", False),
        ("", False),
    ],
)
def test_script_is_ngem(script, expected):
    """Test script_is_ngem picks up the nGEM switch and nothing else"""
    assert script_is_ngem(script) is expected


def test_script_is_ngem_after_transform():
    """Test a script the transform has switched to nGEM is recognised as an nGEM script"""
    job = Mock()
    job.id = "job_test"
    job.inputs = {"ngem": "true", "recon": "false"}
    script = PreScript(value=SCRIPT.strip())
    with patch("fia_api.scripts.transforms.imat_transforms.DEV_MODE", False):
        IMATTransform().apply(script, job)

    assert script_is_ngem(script.value) is True
