Workflows
=========

.. currentmodule:: nauto

Workflows are JSON, XML or CSV documents of steps; :doc:`/reference/actions` lists every
action. From Python, load them with :func:`load` or :func:`loads` and run them with
:func:`run` or the :class:`Runner`.

.. autoclass:: Workflow
   :members:

.. autoclass:: Step
   :members:

.. autoclass:: Limits
   :members:

.. py:data:: ACTIONS

   The names of every workflow action.
