"""Sign people up on the demo site: one nauto script that runs anywhere.

Serve the demo site first:     python -m http.server 8000 --directory examples/site
Run it (a browser opens):      python examples/signup.py --var name="Grace Hopper"
One run per row, 3 at a time:  nauto run examples/signup.py --data examples/users.csv -j 3
On a nauto job service:        nauto submit examples/signup.py --data examples/users.csv
"""

import nauto


@nauto.task
def signup(
    page: nauto.Page,
    name: str = "Ada Lovelace",
    country: str = "Japan",
    base_url: str = "http://127.0.0.1:8000",
) -> str:
    """Fill in and submit the sign-up form; returns the greeting."""
    page.goto(f"{base_url}/form.html")

    # fill() replaces a value at once; type() sends real key events, one by one.
    page.fill("#name", name)
    page.type("#email", "ada@example.com", delay=0.01)
    page.fill("#password", f"{name}-secret")
    page.select("#country", label=country)
    page.check("#agree")

    # The keyboard: a chord, then a modifier held down while the page watches.
    page.press("#bio", "Shift+KeyH")
    page.type("#bio", "ello from nauto")
    page.key_down("Shift")
    page.assert_text("#shift", "yes")
    page.key_up("Shift")

    page.click("#submit")
    page.wait_for("#result", timeout=5)
    page.assert_text("#result", f"Welcome, {name}! ({country})", exact=True)
    page.assert_value("#bio", "Hello from nauto")

    greeting = page.text("#result")
    nauto.log(greeting)

    # It is plain Python: loops, conditions and functions work as usual.
    for field in ["#name", "#email"]:
        page.clear(field)
        page.assert_value(field, "")
    return greeting


if __name__ == "__main__":
    nauto.main()
