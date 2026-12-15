Runner and configuration
========================

.. currentmodule:: nauto

:func:`nauto.run` and :func:`nauto.browser` cover most uses. The :class:`Runner` is the
engine underneath: it runs many jobs in parallel on a pool of browsers.

Runner
------

.. autoclass:: Runner
   :members:

Configuration
-------------

Every setting has a ``NAUTO_*`` environment variable; :doc:`/reference/settings` lists
them all with their defaults.

.. autoclass:: RunnerConfig
   :members:
   :undoc-members:

.. autoclass:: NetworkPolicy
   :members:
   :undoc-members:

Browsers
--------

.. autoclass:: BrowserSpec
   :members:

.. autoclass:: Capabilities
   :members:

.. autoclass:: Capability
   :members:
   :undoc-members:

Jobs
----

.. autoclass:: Job
   :members:

.. autoclass:: TaskRun
   :members:

.. autoclass:: WorkflowRun
   :members:

Sessions
--------

.. autoclass:: SessionManager
   :members:

.. autoclass:: ManagedSession
   :members:

Locators
--------

.. autoclass:: Locator
   :members:
