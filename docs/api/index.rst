Python API
==========

Everything public is a name of the ``nauto`` package: ``import nauto`` and use
``nauto.Page``, ``nauto.run``, ``nauto.RunnerConfig`` and so on. The modules behind them
are internal and may move between releases.

.. automodule:: nauto
   :no-members:

Where to start
--------------

* :doc:`functions`: ``nauto.task``, ``nauto.run``, ``nauto.browser`` and the other
  functions scripts call.
* :doc:`page`: :class:`~nauto.Page`, :class:`~nauto.Element`, :class:`~nauto.Frame` and
  :class:`~nauto.Browser`, the synchronous API that tasks and tests use.
* :doc:`expect`: assertions that retry until they hold.
* :doc:`async`: the same API for ``async`` code.
* :doc:`running`: the :class:`~nauto.Runner`, its configuration, jobs, browsers and
  sessions.
* :doc:`results`: what a run reports, and its events.
* :doc:`workflows`: JSON, XML and CSV workflows from Python.
* :doc:`errors`: the exceptions nauto raises.

Conventions
-----------

Timeouts are in seconds; ``timeout=None`` means the configured default (``step_timeout``,
10 s, or ``navigation_timeout``, 30 s, for navigations).

Selectors are CSS by default, plus ``text=...``, ``role=button[name="Save"]``, ``id=...``,
``xpath=...`` or ``//...``, and ``ref=e12`` (from :meth:`Page.snapshot
<nauto.Page.snapshot>`), chained with ``>>``. In scripts and tests an action whose
selector matches several elements fails with ``AMBIGUOUS_LOCATOR``: narrow it, or pick
one with ``.first``, ``.nth(i)`` or ``.filter(has_text=...)``. Workflows act on the first
match.
