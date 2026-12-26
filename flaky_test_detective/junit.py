"""Bounded, data-minimising JUnit XML parser."""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from xml.etree import ElementTree as ET

MAX_REPORT_BYTES = 2 * 1024 * 1024
MAX_TEST_CASES = 10_000
MAX_XML_DEPTH = 32
MAX_NAME_LENGTH = 512


class InvalidReport(ValueError):
    """The supplied report cannot be interpreted without ambiguity."""


@dataclass(frozen=True)
class TestResult:
    suite: str
    classname: str
    name: str
    status: str
    duration_ms: int | None


def _tag(element):
    return element.tag.rsplit("}", 1)[-1]


def _name(value, label, default=None):
    value = default if value is None else value
    if value is None or not value.strip() or len(value.encode("utf-8")) > MAX_NAME_LENGTH or "\x00" in value:
        raise InvalidReport(f"invalid {label}")
    return value


def _duration(value):
    if value is None:
        return None
    try:
        seconds = Decimal(value)
        if not seconds.is_finite() or seconds < 0 or seconds > 86400:
            raise ValueError
        return int(seconds * 1000)
    except (InvalidOperation, ValueError, OverflowError):
        raise InvalidReport("duration must be finite and between zero and one day") from None


def parse_report(payload: bytes) -> list[TestResult]:
    if not payload or len(payload) > MAX_REPORT_BYTES:
        raise InvalidReport("report must be between 1 byte and 2 MiB")
    try:
        text = payload.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise InvalidReport("report must use UTF-8") from None
    # Reject all DTDs/entities (including encoded UTF-16 above), before XML parsing.
    if "<!DOCTYPE" in text.upper() or "<!ENTITY" in text.upper():
        raise InvalidReport("DTD and custom entity declarations are forbidden")
    try:
        root = ET.fromstring(text)
    except (ET.ParseError, ValueError):
        raise InvalidReport("malformed JUnit XML") from None
    if _tag(root) not in {"testsuite", "testsuites"}:
        raise InvalidReport("root must be testsuite or testsuites")

    results, seen = [], set()
    stack = [(root, "", 1)]
    while stack:
        node, suite, depth = stack.pop()
        if depth > MAX_XML_DEPTH:
            raise InvalidReport("report XML is nested too deeply")
        tag = _tag(node)
        if tag == "testsuite":
            component = _name(node.attrib.get("name"), "suite", "(unnamed-suite)")
            # Escape separators to keep nested suite paths distinct.
            component = component.replace("~", "~0").replace("/", "~1")
            suite = f"{suite}/{component}" if suite else component
            if len(suite.encode("utf-8")) > MAX_NAME_LENGTH:
                raise InvalidReport("suite path is too long")
        if tag == "testcase":
            if len(results) >= MAX_TEST_CASES:
                raise InvalidReport("too many test cases")
            if not suite:
                raise InvalidReport("testcase must belong to a testsuite")
            classname = _name(node.attrib.get("classname"), "classname", "(unknown-class)")
            name = _name(node.attrib.get("name"), "testcase name")
            identity = (suite, classname, name)
            if identity in seen:
                raise InvalidReport("duplicate testcase in one run; submit each execution as a separate run")
            seen.add(identity)
            statuses = {_tag(child) for child in node}
            if statuses & {"error", "failure"}:
                status = "failed"
            elif "skipped" in statuses:
                status = "skipped"
            else:
                status = "passed"
            results.append(TestResult(suite, classname, name, status, _duration(node.attrib.get("time"))))
        else:
            stack.extend((child, suite, depth + 1) for child in reversed(list(node)))
    if not results:
        raise InvalidReport("report contains no test cases")
    return results
