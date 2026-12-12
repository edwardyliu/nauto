"""Report on a public web page: its title, headings and links."""

import nauto


@nauto.task
def page_report(page: nauto.Page, url: str = "https://example.com") -> dict[str, object]:
    """Open a page and report its title, main headings and links."""
    page.goto(url)
    report: dict[str, object] = {
        "title": page.title(),
        "headings": page.texts("h1, h2"),
        "links": page.links()[:50],
    }
    nauto.log(f"{report['title']!r} has {len(page.links())} links")
    return report


if __name__ == "__main__":
    nauto.main()
