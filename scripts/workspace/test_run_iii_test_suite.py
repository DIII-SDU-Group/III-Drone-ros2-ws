"""run_iii_test_suite.sh: pytest-xdist arguments of a suite (parallel_args)."""

import subprocess
from pathlib import Path

SCRIPT = Path(__file__).with_name("run_iii_test_suite.sh")


def _parallel_args(mode: str, xdist_args: str) -> list:
    # Define the script's parallel_args alone and read its output the way the
    # stages do (mapfile), one argument per line.
    program = (
        f'eval "$(sed -n \'/^parallel_args()/,/^}}/p\' "{SCRIPT}")"\n'
        f"xdist_args=({xdist_args})\n"
        f'mapfile -t args < <(parallel_args {mode})\n'
        'printf "<%s>\\n" "${args[@]}"\n'
        'echo "count=${#args[@]}"\n'
    )
    out = subprocess.run(["bash", "-c", program], check=True, capture_output=True, text=True).stdout
    lines = out.splitlines()
    count = int(lines[-1].split("=", 1)[1])
    return [line[1:-1] for line in lines[:-1]][:count]


def test_without_xdist_a_parallel_suite_gets_no_argument_at_all():
    # An empty argument is a path: pytest would collect the whole workspace.
    assert _parallel_args("parallel", "") == []


def test_with_xdist_a_parallel_suite_gets_its_arguments():
    assert _parallel_args("parallel", "-n 4 --dist loadgroup") == ["-n", "4", "--dist", "loadgroup"]


def test_a_serial_suite_gets_none():
    assert _parallel_args("serial", "-n 4") == []
