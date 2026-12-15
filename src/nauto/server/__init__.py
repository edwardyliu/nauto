"""The optional job service (``pip install 'nauto[server]'``): a Flask API that queues
browser-automation tasks in Redis and RQ workers that run them with the nauto runner.

The library (``import nauto``) never imports this package.
"""

from nauto.server.app import create_app

__all__ = ["create_app"]
