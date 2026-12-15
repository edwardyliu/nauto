Pages and elements
==================

.. currentmodule:: nauto

The synchronous browser API: what tasks, tests and :func:`nauto.browser` use. Every
method waits for what it needs (the element to be visible, enabled and stable) up to its
timeout. The :doc:`asynchronous classes <async>` have the same members as coroutines.

Page
----

.. autoclass:: Page()
   :members:
   :inherited-members:

Element
-------

.. autoclass:: Element()
   :members:

Frame
-----

.. autoclass:: Frame()
   :members:

Browser
-------

.. autoclass:: Browser()
   :members:
