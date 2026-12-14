"""Using nauto as a library: run tasks and workflows from your own (async) Python code.

Serve the demo site first:  python -m http.server 8000 --directory examples/site
Then:                       python examples/library_usage.py [base_url]
"""

from __future__ import annotations

import asyncio
import sys

import nauto
from nauto.workflows.ir import AssertText, Check, Click, Fill, Goto, SelectOption

# A declarative workflow built in code (JSON, XML and CSV files compile to the same thing).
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


@nauto.task
async def headline(page: nauto.AsyncPage, base_url: str) -> str:
    """An async task: it receives an AsyncPage and awaits its methods."""
    await page.goto(f"{base_url}/index.html")
    return await page.text("h1")


async def main(base_url: str) -> nauto.RunReport:
    signup = nauto.load_script("examples/signup.py").task()  # the task of a script file
    rows = nauto.load_rows("examples/users.csv")  # one run per row
    jobs = nauto.Job.task_matrix(signup, rows, inputs={"base_url": base_url})
    config = nauto.RunnerConfig(concurrency=3, contexts_per_pod=3)

    async with nauto.Runner(config) as runner:
        async for result in runner.stream(jobs):  # results as soon as each run finishes
            print(f"{result.status.value:<7} {result.name}: {result.value}")
        # The same runner (and its warm browser) runs workflows and other tasks too.
        report = await runner.run(
            [
                nauto.Job.of(
                    SIGNUP,
                    variables={"base_url": base_url, "name": "Ada Lovelace", "country": "Japan"},
                ),
                nauto.Job.of_task(headline, {"base_url": base_url}),
            ]
        )
    return report


if __name__ == "__main__":
    report = asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"))
    print(f"workflow: {report.jobs[0].status.value}; headline: {report.jobs[1].value!r}")
