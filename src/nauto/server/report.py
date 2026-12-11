"""Task reports: a CSV attachment and an HTML/plain-text email.

Everything interpolated into the email comes from users or scraped pages, so every value
is HTML-escaped, and CSV cells that a spreadsheet would treat as a formula (leading
``=``, ``+``, ``-``, ``@``, tab or CR) are neutralised with a leading apostrophe (OWASP
CSV-injection guidance). Addresses are validated before use and the modern
``EmailMessage`` API rejects header injection.
"""

from __future__ import annotations

import csv
import html
import io
from collections.abc import Sequence
from datetime import datetime
from email.message import EmailMessage
from pathlib import Path
from typing import Final

from nauto.engine.artifacts import safe_name
from nauto.server.planning import ReportLine

__all__ = ["build_csv", "build_message", "csv_safe"]

HEADER: Final = ("usrId", "env", "name", "orderId", "memos", "status", "error")
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")
_MAX_ATTACHMENTS_BYTES: Final = 15 * 1024 * 1024


def csv_safe(value: str) -> str:
    """Prefix values a spreadsheet would evaluate as formulas."""
    return f"'{value}" if value.startswith(_FORMULA_PREFIXES) else value


def build_csv(lines: Sequence[ReportLine]) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(HEADER)
    for line in lines:
        writer.writerow(
            csv_safe(value)
            for value in (
                line.user,
                line.env,
                line.name,
                line.order_id,
                line.memos,
                line.status,
                line.error,
            )
        )
    return buffer.getvalue().encode("utf-8")


def _html(task_id: str, opened: datetime, closed: datetime, lines: Sequence[ReportLine]) -> str:
    def cell(value: str) -> str:
        return f"<td>{html.escape(value)}</td>"

    rows = "\n".join(
        "<tr>"
        + "".join(cell(v) for v in (line.user, line.env, line.name, line.order_id, line.status))
        + "</tr>"
        for line in lines
    )
    passed = sum(line.status == "passed" for line in lines)
    return f"""<!doctype html>
<html><head><meta charset="utf-8"><title>nauto report</title></head>
<body style="font-family: system-ui, sans-serif; color: #1f2328; max-width: 760px; margin: auto">
<h1 style="font-size: 1.5em">nauto report</h1>
<p>Task <code>{html.escape(task_id)}</code><br>
Started {html.escape(opened.isoformat(timespec="seconds"))},
finished {html.escape(closed.isoformat(timespec="seconds"))}<br>
{passed} of {len(lines)} workflow(s) passed.</p>
<table cellpadding="6" style="border-collapse: collapse; width: 100%">
<tr style="background: #eee; text-align: left"><th>User ID</th><th>Env</th><th>Name</th>
<th>Order ID</th><th>Status</th></tr>
{rows}
</table>
<p style="font-size: 0.8em; color: #57606a">The full results are attached as CSV.</p>
</body></html>"""


def build_message(
    *,
    sender: str,
    recipient: str,
    task_id: str,
    opened: datetime,
    closed: datetime,
    lines: Sequence[ReportLine],
    snapshots: Sequence[Path] = (),
) -> EmailMessage:
    """Assemble the report email with the CSV and HTML snapshots attached."""
    passed = sum(line.status == "passed" for line in lines)
    message = EmailMessage()
    message["From"] = sender
    message["To"] = recipient
    message["Subject"] = f"nauto report: {passed}/{len(lines)} passed"
    message.set_content(
        f"nauto task {task_id} finished: {passed} of {len(lines)} workflow(s) passed.\n"
        "The full results are attached as CSV.\n"
    )
    message.add_alternative(_html(task_id, opened, closed, lines), subtype="html")
    message.add_attachment(
        build_csv(lines),
        maintype="text",
        subtype="csv",
        filename=f"{safe_name(task_id, 'report')}.csv",
    )
    budget = _MAX_ATTACHMENTS_BYTES
    for path in snapshots:
        size = path.stat().st_size
        if size > budget:
            break
        budget -= size
        message.add_attachment(
            path.read_bytes(),
            maintype="text",
            subtype="html",
            filename=safe_name(path.name, "snapshot.html"),
        )
    return message
