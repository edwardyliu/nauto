"""Scrape the demo shop: structured extraction, tables, network capture and downloads.

Serve the demo site first:  python -m http.server 8000 --directory examples/site
Then:                       python examples/scrape.py
"""

import nauto


@nauto.task
def shop(page: nauto.Page, base_url: str = "http://127.0.0.1:8000", pages: int = 2) -> dict:
    """Collect the shop's products (loading more of them), its stock table and its report."""
    page.goto(f"{base_url}/shop.html")
    page.block("image", "font")  # faster: skip what a scraper does not need

    # The shop loads more products with fetch(): keep its JSON responses.
    page.capture_responses("*/products.json*")
    for _ in range(pages - 1):
        page.click("#more")
        batch = page.wait_for_response("*/products.json*").json()
        nauto.log(f"the shop sent {len(batch['products'])} more products")

    data = page.extract(
        {
            "title": "h1",
            "products": nauto.each(
                ".product",
                {"name": "h2", "price": ".price", "url": "a::attr(href)", "tags": [".tag"]},
            ),
        }
    )
    data["stock"] = page.table("#stock")
    data["report"] = page.download("#report").name  # saved in ./nauto-artifacts
    nauto.log(f"{len(data['products'])} products, {len(data['stock'])} stock rows")
    return data


if __name__ == "__main__":
    nauto.main()
