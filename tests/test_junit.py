import pytest

from flaky_test_detective.junit import InvalidReport, parse_report


def test_nested_suites_and_status():
    rows = parse_report(b'<testsuites><testsuite name="root"><testsuite name="nested"><testcase classname="A" name="ok" time="0.12"/><testcase classname="A" name="bad"><error/></testcase><testcase classname="B" name="skip"><skipped/></testcase></testsuite></testsuite></testsuites>')
    assert [(r.suite, r.status, r.duration_ms) for r in rows] == [
        ("root/nested", "passed", 120), ("root/nested", "failed", None), ("root/nested", "skipped", None)
    ]


@pytest.mark.parametrize("payload", [
    b"<!DOCTYPE x [<!ENTITY ext SYSTEM 'file:///etc/passwd'>]><testsuite><testcase name='&ext;'/></testsuite>",
    b"<testsuite><testcase name='bad'/><testcase name='bad'/></testsuite>",
    b"<testsuite><testcase time='NaN' name='bad'/></testsuite>",
    b"<testsuite><testcase time='Infinity' name='bad'/></testsuite>",
    b"<testsuite><testcase time='86401' name='bad'/></testsuite>",
    b"<testsuite><testcase/></testsuite>",
    b"<testsuite/>",
    b"<testsuite>",
    b"<testsuites><testcase name='x'/></testsuites>",
    '<testsuite><testcase name="x"/></testsuite>'.encode("utf-16"),
    b"<testsuite>" + b"<x>" * 32 + b"<testcase name='x'/>" + b"</x>" * 32 + b"</testsuite>",
    b"<testsuite>" + b"".join(f"<testcase name='t{i}'/>".encode() for i in range(10_001)) + b"</testsuite>",
    ('<testsuite><testcase name="' + '🌟' * 129 + '"/></testsuite>').encode(),
])
def test_reject_invalid(payload):
    with pytest.raises(InvalidReport):
        parse_report(payload)


def test_namespaced_xml_and_no_failure_messages():
    rows = parse_report(b'<testsuite xmlns="urn:example" name="api"><testcase name="x" classname="C"><failure message="secret">stack trace</failure></testcase></testsuite>')
    assert rows[0].status == "failed"
    assert "secret" not in repr(rows[0])
