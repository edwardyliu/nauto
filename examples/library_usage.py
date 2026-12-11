"""Using nauto as a library: build workflows in code, fan them out, inspect results.

Run the demo site first:  python -m http.server 8000 --directory examples/site
Then:                     python examples/library_usage.py [base_url]
"""

from __future__ import annotations

import asyncio
import sys

import nauto
from nauto.ir import AssertText, Check, Click, Fill, Goto, SelectOption

SIGNUP = nauto.Workflow(
    name="signup-from-code",
    steps=(
        Goto(url="${base_url}/form.html"),
        Fill(selector="#name", value="${name}"),
        SelectOption(selector="#country", text="${country}"),
        Check(selector="#agree"),
        Click(selector="#submit"),
        AssertText(selector="#result", text="Welcome, ${name}!"),
    ),
)


async def main(base_url: str) -> nauto.RunReport:
    rows = nauto.load_rows("examples/users.csv")  # one job per row
    jobs = nauto.Job.matrix([SIGNUP], rows, variables={"base_url": base_url})
    config = nauto.RunnerConfig(concurrency=3, contexts_per_pod=3)

    async with nauto.Runner(config) as runner:
        async for result in runner.stream(jobs):  # results as soon as each job finishes
            print(f"{result.status.value:<7} {result.name} ({result.duration_ms:.0f} ms)")
        # The same runner (and its warm browser) can run more work afterwards.
        waits = nauto.load("examples/waits.xml")
        report = await runner.run([nauto.Job.of(*waits, variables={"base_url": base_url})])
    return report


if __name__ == "__main__":
    report = asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
    print(f"waits.xml: {report.jobs[0].status.value}; outputs: {report.jobs[0].outputs}")
