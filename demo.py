"""Send four synthetic JUnit runs to a running API; no third-party data."""
from argparse import ArgumentParser
from json import dumps, loads
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from xml.etree.ElementTree import Element, SubElement, tostring


def run_xml(outcomes):
    suite = Element("testsuite", name="unit")
    for name, outcome in outcomes.items():
        case = SubElement(suite, "testcase", classname="DemoAPI", name=name, time="0.075")
        if outcome == "failed":
            SubElement(case, "failure", message="synthetic failure")
        elif outcome == "skipped":
            SubElement(case, "skipped")
    return tostring(suite, encoding="utf-8")


def call(base, path, params=None, content=None):
    if params:
        path += "?" + urlencode(params)
    req = Request(base.rstrip("/") + path, data=content,
                  headers={"Content-Type": "application/xml"} if content is not None else {})
    with urlopen(req, timeout=10) as response:
        return response.status, loads(response.read())


def main():
    parser = ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--project", default="synthetic-demo")
    args = parser.parse_args()
    path = f"/v1/projects/{args.project}"
    # A=3 switches/3 opportunities, B=1/3, C=always fails, D=skipped in one run.
    samples = [
        ("passed", "failed", "failed", "passed"),
        ("failed", "passed", "failed", "skipped"),
        ("passed", "passed", "failed", "failed"),
        ("failed", "passed", "failed", "passed"),
    ]
    names = ["alternating", "recovered", "consistently_broken", "skip_then_flip"]
    # Reverse the arrival order to exercise event-time ordering.
    for i in (3, 1, 0, 2):
        code, result = call(args.base_url, path + "/runs", {
            "run_key": f"build-{i + 1}", "started_at": f"2026-12-{i + 1:02d}T10:00:00Z",
        }, run_xml(dict(zip(names, samples[i]))))
        print(f"{code}: {result['run_key']} ({result['test_count']} results)")
    for endpoint, params in [
        ("/flaky", {}), ("/history", {"suite": "unit", "classname": "DemoAPI", "name": "alternating"}), ("/trends", {})
    ]:
        _, results = call(args.base_url, path + endpoint, params)
        print(f"\n{endpoint}:\n{dumps(results, indent=2)}")


if __name__ == "__main__":
    main()
