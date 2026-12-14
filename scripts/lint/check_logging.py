#!/usr/bin/env python3
"""Logging lint for III packages (docs/logging-conventions.md).

Checks, each a rule of the logging conventions:

``cpp-callback``
    In a C++ callback body (a lambda passed to ``create_subscription``,
    ``create_wall_timer`` or ``create_timer``; a method bound with
    ``std::bind(&X::m`` in such a call; a method named ``*Callback``,
    ``*Timer``, ``tick``, ``onTick``, ``onRunning``, ``computeReference`` or
    ``updateSetpoint``; and a method of the same file that ``tick``,
    ``onTick`` or ``onRunning`` calls) an ``RCLCPP_INFO|WARN|ERROR`` must be ``_THROTTLE`` or
    ``_ONCE``, or carry a ``// log: <kind>`` marker on its first line or the
    line above (``edge <flag>``, ``once-per-goal``, ``per-request``,
    ``throttled ...``, ``once``); the marker on the callback's header line
    (or the line above) covers its whole body.
``py-callback``
    The same for ``get_logger().info|warn|warning|error`` in a Python function
    passed to ``create_timer`` or ``create_subscription``: a
    ``throttle_duration_sec``/``once`` argument or a ``# log: <kind>`` marker.
``py-silent``
    An ``except`` whose body is only ``pass`` or ``return`` logs, returns the
    exception to its caller (``return {"error": str(exc)}``), or carries
    ``# silent: <reason>`` (on the ``except`` line or the statement).
``py-print``
    No ``print(`` in a module of the daemon or the Runtime API outside
    ``if __name__ == "__main__":`` and ``main()`` (command-line output), unless
    the line carries ``# log: cli``.
``bare-message``
    No log message ending in a bare ``failed.``, ``Error occurred.`` or
    ``Process is not running.``: say why.

Usage: ``check_logging.py [--rules r1,r2] PATH...`` (directories are scanned
for ``*.cpp``, ``*.hpp`` and ``*.py``). Exit 1 with one line per finding.
"""

from __future__ import annotations

import argparse
import ast
from dataclasses import dataclass
from pathlib import Path
import re
import sys

ALL_RULES = ("cpp-callback", "py-callback", "py-silent", "py-print", "bare-message")

MARKER_KINDS = ("edge", "once-per-goal", "per-request", "throttled", "once")
CPP_MARKER = re.compile(r"//\s*log:\s*(" + "|".join(re.escape(kind) for kind in MARKER_KINDS) + r")\b")
PY_MARKER = re.compile(r"#\s*log:\s*(" + "|".join(re.escape(kind) for kind in MARKER_KINDS) + r")\b")
PY_SILENT = re.compile(r"#\s*silent:\s*\S")
PY_CLI = re.compile(r"#\s*log:\s*cli\b")

CPP_CALLBACK_NAME = re.compile(r"(Callback|Timer)$|^(tick|onTick|onRunning|computeReference|updateSetpoint)$")
CPP_TICK_NAME = re.compile(r"^(tick|onTick|onRunning)$")
CPP_CALL = re.compile(r"\b(\w+)\s*\(")
CPP_UNTHROTTLED = re.compile(r"\bRCLCPP_(INFO|WARN|ERROR)\s*\(")
CPP_REGISTRATION = re.compile(r"\bcreate_(subscription|wall_timer|timer)\s*(<[^;{}]*?>)?\s*\(")
CPP_BIND = re.compile(r"std::bind\s*\(\s*&\s*(?:\w+::)*(\w+)")
# ``Ret Class::name(args) [const] [override] {`` at namespace level.
CPP_DEFINITION = re.compile(r"(?:\w+::)+(~?\w+)\s*\(")
BARE_MESSAGE = re.compile(r"(?:\bfailed|\bError occurred|\bProcess is not running)\.\s*$")
LOG_CALL_HINT = re.compile(
    r"RCLCPP_\w+|get_logger\(\)\.\w+|\b(?:LOGGER|logger|_LOGGER|LIFECYCLE_LOGGER|log)\.(?:debug|info|warning|warn|error|exception|critical)\b|_log_(?:info|warn|error|debug)\b"
)
PY_LOG_METHODS = {"info", "warn", "warning", "error"}
PY_ANY_LOG = {"debug", "info", "warn", "warning", "error", "exception", "critical", "fatal", "log"}


@dataclass(frozen=True)
class Finding:
    path: Path
    line: int
    rule: str
    text: str

    def __str__(self) -> str:
        return f"{self.path}:{self.line}: [{self.rule}] {self.text}"


# -- C++ ---------------------------------------------------------------------------------


def _blank_cpp(source: str) -> str:
    """The source with comments, string and char literals blanked (same length and lines)."""
    out = []
    i, n = 0, len(source)
    while i < n:
        c = source[i]
        nxt = source[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            j = source.find("\n", i)
            j = n if j < 0 else j
            out.append(" " * (j - i))
            i = j
        elif c == "/" and nxt == "*":
            j = source.find("*/", i + 2)
            j = n if j < 0 else j + 2
            out.append("".join(ch if ch == "\n" else " " for ch in source[i:j]))
            i = j
        elif c == "R" and nxt == '"':
            match = re.match(r'R"([^(\s]*)\(', source[i:])
            if match:
                end = source.find(")" + match.group(1) + '"', i)
                j = n if end < 0 else end + len(match.group(1)) + 2
                out.append("".join(ch if ch == "\n" else " " for ch in source[i:j]))
                i = j
            else:
                out.append(c)
                i += 1
        elif c == '"' or (c == "'" and not (i > 0 and source[i - 1].isalnum())):
            # A string or char literal (a ' after a digit is a digit separator).
            j = i + 1
            while j < n and source[j] != c and source[j] != "\n":
                j += 2 if source[j] == "\\" and j + 1 < n and source[j + 1] != "\n" else 1
            closed = j < n and source[j] == c
            if closed:
                j += 1
            inner = j - i - (2 if closed else 1)
            out.append(c + " " * max(0, inner) + (c if closed else ""))
            i = j
        else:
            out.append(c)
            i += 1
    return "".join(out)


def _match_brace(blank: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(blank)):
        if blank[index] == "{":
            depth += 1
        elif blank[index] == "}":
            depth -= 1
            if depth == 0:
                return index
    return len(blank) - 1


def _match_paren(blank: str, open_index: int) -> int:
    depth = 0
    for index in range(open_index, len(blank)):
        if blank[index] == "(":
            depth += 1
        elif blank[index] == ")":
            depth -= 1
            if depth == 0:
                return index
    return len(blank) - 1


def _line_of(text: str, index: int) -> int:
    return text.count("\n", 0, index) + 1


def _function_bodies(blank: str) -> list[tuple[str, int, int, int]]:
    """``(name, header_index, body_start, body_end)`` of each out-of-class method definition."""
    bodies = []
    for match in CPP_DEFINITION.finditer(blank):
        name = match.group(1)
        paren = match.end() - 1
        close = _match_paren(blank, paren)
        rest = blank[close + 1:close + 400]
        head = re.match(r"\s*(?:const\s*)?(?:noexcept\s*)?(?:override\s*)?(?:final\s*)?(?:->\s*[\w:<>,\s*&]+)?\s*(?::[^;{]*)?\{", rest)
        if head is None:
            continue
        # A call inside a body (``Foo::bar(x) {`` cannot be a call followed by a brace).
        start = close + 1 + head.end() - 1
        bodies.append((name, match.start(), start, _match_brace(blank, start)))
    return bodies


def _registered_callbacks(blank: str) -> tuple[list[tuple[int, int, int]], set[str]]:
    """``(header_index, body_start, body_end)`` of lambdas passed to a registration call, and
    the names bound with std::bind there."""
    lambdas, bound = [], set()
    for match in CPP_REGISTRATION.finditer(blank):
        paren = blank.find("(", match.end() - 1)
        close = _match_paren(blank, paren)
        call = blank[paren:close + 1]
        for bind in CPP_BIND.finditer(call):
            bound.add(bind.group(1))
        for lam in re.finditer(r"\[[^\[\]]*\]\s*\([^()]*(?:\([^()]*\)[^()]*)*\)\s*(?:mutable\s*)?(?:->\s*[\w:<>]+\s*)?\{", call):
            start = paren + lam.end() - 1
            lambdas.append((match.start(), start, _match_brace(blank, start)))
    return lambdas, bound


def check_cpp(path: Path, source: str, rules: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    lines = source.split("\n")
    blank = _blank_cpp(source)
    if "cpp-callback" in rules:
        lambdas, bound = _registered_callbacks(blank)
        regions = list(lambdas)
        bodies = _function_bodies(blank)
        callbacks = {name for name, _, _, _ in bodies if CPP_CALLBACK_NAME.search(name) or name in bound}
        # A method a behavior-tree tick calls runs at the tree's rate too: a
        # condition's onTick() logged at INFO from evaluate() at 9 Hz
        # (2026-12-10). Same-file methods called directly from a tick.
        defined = {name for name, _, _, _ in bodies}
        for name, _, start, end in bodies:
            if not CPP_TICK_NAME.match(name):
                continue
            for call in CPP_CALL.finditer(blank, start, end):
                if call.group(1) in defined:
                    callbacks.add(call.group(1))
        for name, header, start, end in bodies:
            if name in callbacks:
                regions.append((header, start, end))
        seen: set[int] = set()
        for header, start, end in regions:
            # A marker on the callback's header (or the line above, or up to
            # its opening brace) covers its whole body: ``// log: per-request``
            # on a service callback, ``// log: once-per-goal`` on a BT tick
            # that runs once per execution.
            first, last = _line_of(blank, header), _line_of(blank, start)
            if any(CPP_MARKER.search(line) for line in lines[max(0, first - 3):last]):
                continue
            for call in CPP_UNTHROTTLED.finditer(blank, start, end):
                line = _line_of(blank, call.start())
                if line in seen:
                    continue
                seen.add(line)
                here = lines[line - 1]
                above = lines[line - 2] if line >= 2 else ""
                if CPP_MARKER.search(here) or CPP_MARKER.search(above):
                    continue
                findings.append(Finding(
                    path, line, "cpp-callback",
                    f"unthrottled {call.group(0).rstrip('( ')} in a callback: _THROTTLE, _ONCE or '// log: edge <flag>'",
                ))
    if "bare-message" in rules:
        findings += _bare_messages(path, lines, cpp=True)
    return findings


def _bare_messages(path: Path, lines: list[str], *, cpp: bool) -> list[Finding]:
    findings = []
    literal = re.compile(r'"((?:[^"\\]|\\.)*)"')
    for number, line in enumerate(lines, start=1):
        window = " ".join(lines[max(0, number - 3):number])
        if not LOG_CALL_HINT.search(window):
            continue
        for match in literal.finditer(line):
            text = match.group(1)
            if BARE_MESSAGE.search(text) and not re.search(r"[%{]", text):
                findings.append(Finding(path, number, "bare-message", f"bare message {text!r}: say why"))
    return findings


# -- Python ------------------------------------------------------------------------------


def _is_log_call(node: ast.AST, methods: set[str]) -> bool:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr not in methods:
        return False
    value = node.func.value
    return isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and value.func.attr == "get_logger"


def _logs(node: ast.AST) -> bool:
    """Whether a statement logs (any logger method or print)."""
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Attribute) and (func.attr in PY_ANY_LOG or func.attr.startswith("_log")):
                return True
            if isinstance(func, ast.Name) and (func.id in ("print", "daemon_log") or func.id.startswith("_log")):
                return True
    return False


def _callback_functions(tree: ast.AST) -> list[ast.AST]:
    """Functions (and lambdas) passed to create_timer / create_subscription."""
    by_name: dict[str, list[ast.AST]] = {}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            by_name.setdefault(node.name, []).append(node)
    found: list[ast.AST] = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr in ("create_timer", "create_subscription")):
            continue
        index = 1 if node.func.attr == "create_timer" else 2
        candidates = list(node.args[index:index + 1]) + [kw.value for kw in node.keywords if kw.arg == "callback"]
        for arg in candidates:
            if isinstance(arg, ast.Lambda):
                found.append(arg)
            elif isinstance(arg, ast.Attribute):
                found += by_name.get(arg.attr, [])
            elif isinstance(arg, ast.Name):
                found += by_name.get(arg.id, [])
    return found


def _main_lines(tree: ast.AST) -> set[int]:
    """Lines of ``if __name__ == "__main__":`` blocks and ``main()`` functions."""
    lines: set[int] = set()
    for node in ast.walk(tree):
        block = None
        if isinstance(node, ast.If) and isinstance(node.test, ast.Compare):
            left = node.test.left
            if isinstance(left, ast.Name) and left.id == "__name__":
                block = node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in ("main", "_main"):
            block = node
        if block is not None:
            lines.update(range(block.lineno, (block.end_lineno or block.lineno) + 1))
    return lines


def check_python(path: Path, source: str, rules: set[str], *, silent_scope: bool, print_scope: bool) -> list[Finding]:
    findings: list[Finding] = []
    lines = source.split("\n")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return [Finding(path, exc.lineno or 1, "syntax", str(exc))]

    def marked(pattern: re.Pattern, first: int, last: int) -> bool:
        window = lines[max(0, first - 2):last]
        return any(pattern.search(line) for line in window)

    if "py-callback" in rules:
        seen: set[int] = set()
        for function in _callback_functions(tree):
            for node in ast.walk(function):
                if not _is_log_call(node, PY_LOG_METHODS) or node.lineno in seen:
                    continue
                seen.add(node.lineno)
                if any(kw.arg in ("throttle_duration_sec", "once", "skip_first") for kw in node.keywords):
                    continue
                if marked(PY_MARKER, node.lineno, node.end_lineno or node.lineno):
                    continue
                findings.append(Finding(
                    path, node.lineno, "py-callback",
                    f"unthrottled get_logger().{node.func.attr} in a timer/subscription callback: "
                    "throttle_duration_sec, once or '# log: edge <flag>'",
                ))
    if "py-silent" in rules and silent_scope:
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            if not all(isinstance(statement, (ast.Pass, ast.Return)) for statement in node.body):
                continue
            if any(_logs(statement) for statement in node.body):
                continue
            # A return that carries the exception (``return {"error": str(exc)}``)
            # hands it to the caller: not swallowed.
            if node.name and any(
                isinstance(statement, ast.Return) and statement.value is not None
                and any(isinstance(sub, ast.Name) and sub.id == node.name for sub in ast.walk(statement.value))
                for statement in node.body
            ):
                continue
            last = max(statement.end_lineno or statement.lineno for statement in node.body)
            if any(PY_SILENT.search(line) for line in lines[node.lineno - 1:last]):
                continue
            kind = "pass" if isinstance(node.body[0], ast.Pass) else "return"
            findings.append(Finding(
                path, node.lineno, "py-silent",
                f"exception swallowed ('except: {kind}') without a log: log it or mark '# silent: <reason>'",
            ))
    if "py-print" in rules and print_scope:
        allowed = _main_lines(tree)
        for node in ast.walk(tree):
            if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "print"
                    and node.lineno not in allowed and not marked(PY_CLI, node.lineno, node.end_lineno or node.lineno)):
                findings.append(Finding(path, node.lineno, "py-print",
                                        "print() in a daemon/Runtime module: use the module logger"))
    if "bare-message" in rules:
        findings += _bare_messages(path, lines, cpp=False)
    return findings


# -- driver ------------------------------------------------------------------------------

# Python packages whose swallowed exceptions and prints are checked (py-silent, py-print).
SILENT_PACKAGES = ("iii_drone_supervision", "iii_drone_runtime", "iii_drone_configuration")
PRINT_PACKAGES = ("iii_drone_supervision", "iii_drone_runtime")
SKIP_DIRS = {"test", "tests", "build", "install", "log", "__pycache__", ".git", "node_modules", "third_party"}


def _files(paths: list[Path]):
    for root in paths:
        if root.is_file():
            yield root
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix not in (".cpp", ".hpp", ".py") or not path.is_file():
                continue
            if SKIP_DIRS.intersection(part for part in path.relative_to(root).parts[:-1]):
                continue
            yield path


def check_paths(paths: list[Path], rules: set[str]) -> list[Finding]:
    findings: list[Finding] = []
    for path in _files(paths):
        source = path.read_text(encoding="utf-8", errors="replace")
        if path.suffix in (".cpp", ".hpp"):
            findings += check_cpp(path, source, rules)
        else:
            parts = set(path.parts)
            findings += check_python(
                path, source, rules,
                silent_scope=bool(parts.intersection(SILENT_PACKAGES)),
                print_scope=bool(parts.intersection(PRINT_PACKAGES)),
            )
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("paths", nargs="+", type=Path)
    parser.add_argument("--rules", default=",".join(ALL_RULES), help="comma-separated subset of " + ", ".join(ALL_RULES))
    args = parser.parse_args(argv)
    rules = {rule.strip() for rule in args.rules.split(",") if rule.strip()}
    unknown = rules.difference(ALL_RULES)
    if unknown:
        parser.error(f"unknown rules: {', '.join(sorted(unknown))}")
    findings = check_paths(args.paths, rules)
    for finding in findings:
        print(finding)
    if findings:
        print(f"{len(findings)} logging finding(s); docs/logging-conventions.md", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
