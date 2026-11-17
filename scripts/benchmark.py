import argparse
import math
import os
import platform
from time import perf_counter

from fastapi.testclient import TestClient

from medassist.config import Settings
from medassist.main import create_app
from medassist.parser import ALIASES, BASIC, EXTENDED, parse_pdf
from scripts.generate_fixtures import CASES, FORMULA_ALIASES, render
from tests.doubles import MemoryDocuments, MemoryStorage


def p95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def sample(call, iterations):
    call()  # warm up the same path
    samples = []
    for _ in range(iterations):
        start = perf_counter()
        call()
        samples.append(perf_counter() - start)
    return p95(samples)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--iterations", type=int, default=100)
    args = parser.parse_args()
    if args.iterations < 20:
        parser.error("--iterations must be at least 20")

    present = recognized = false_positives = 0
    for fixture in CASES:
        required = EXTENDED if fixture.template == "extended" else BASIC
        expected_codes = {row["indicator_code"] for row in fixture.expected()["results"]}
        actual_codes = {
            row.indicator_code for row in parse_pdf(
                render(fixture), fixture.template, aliases={**ALIASES, **FORMULA_ALIASES},
            ).results
        }
        present += len(expected_codes & required)
        recognized += len(actual_codes & expected_codes & required)
        false_positives += len(actual_codes - expected_codes)

    case = next(case for case in CASES if case.pages == 5)
    pdf = render(case)
    expected = case.expected()
    repo, storage = MemoryDocuments(), MemoryStorage()
    app = create_app(
        settings=Settings(_env_file=None, upload_limit=args.iterations + 1),
        authenticate=lambda: "owner", repository=repo, storage=storage,
    )

    def parse():
        result = parse_pdf(pdf)
        if result.model_dump(mode="json") != expected:
            raise RuntimeError("Unexpected parse result")

    with TestClient(app) as client:
        def upload():
            response = client.post(
                "/documents/upload", files={"file": ("synthetic.pdf", pdf, "application/pdf")},
            )
            if response.status_code != 201 or response.json()["parsing"] != expected:
                raise RuntimeError(f"Unexpected upload result (HTTP {response.status_code})")

        parsing = sample(parse, args.iterations)
        uploading = sample(upload, args.iterations)

    print(f"{platform.platform()} / {platform.machine()} / Python {platform.python_version()}")
    print(f"CPU: {platform.processor() or 'unknown'} ({os.cpu_count()} logical CPUs)")
    print(f"Synthetic PDF: {case.pages} pages, {len(pdf)} bytes, {args.iterations} runs per path")
    print(
        f"Preliminary fixtures: {recognized}/{present} expected indicators "
        f"({recognized / present:.1%}), {false_positives} false positives"
    )
    print(f"p95 parse: {parsing:.6f} s (target <= 5 s)")
    print(f"p95 upload via ASGI TestClient with in-memory dependencies: {uploading:.6f} s")
    if parsing > 5 or uploading > 7 or recognized / present < 0.95 or false_positives:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
