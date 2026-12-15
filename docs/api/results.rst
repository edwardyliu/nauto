Results and events
==================

.. currentmodule:: nauto

.. autoclass:: RunReport
   :undoc-members:
   :members:

.. autoclass:: JobResult
   :undoc-members:
   :members:

.. autoclass:: WorkflowResult
   :undoc-members:
   :members:

.. autoclass:: StepResult
   :undoc-members:
   :members:

.. autoclass:: Artifact
   :undoc-members:
   :members:

.. autoclass:: Status
   :members:
   :undoc-members:

Events
------

Pass ``on_event`` to :func:`nauto.run` or the :class:`Runner` to follow a run as it
happens.

.. autoclass:: RunEvent
   :members:

.. py:data:: EventHandler

   ``Callable[[RunEvent], Awaitable[None] | None]``: a function, plain or ``async``, that
   receives every :class:`RunEvent`.
