Async API
=========

.. currentmodule:: nauto

The asynchronous classes behind the synchronous ones, for code that runs on an event
loop: open one with ``async with nauto.async_browser() as browser:`` or get one from the
:class:`Runner`. Their methods are coroutines and otherwise match :doc:`page`.

.. autoclass:: AsyncPage()
   :members:
   :inherited-members:

.. autoclass:: AsyncElement()
   :members:

.. autoclass:: AsyncFrame()
   :members:
   :inherited-members:

.. autoclass:: AsyncBrowser()
   :members:

.. autoclass:: Response()
   :members:
