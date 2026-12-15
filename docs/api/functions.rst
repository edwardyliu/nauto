Functions
=========

.. currentmodule:: nauto

Tasks and runs
--------------

.. autofunction:: task
.. autoclass:: Task
   :members:
   :exclude-members: __init__

.. autofunction:: run
.. autofunction:: main
.. autofunction:: load_script

Browser sessions
----------------

.. autofunction:: browser
.. autofunction:: async_browser
.. autofunction:: connect

Inside a task
-------------

.. autofunction:: expect
   :no-index:

   See :doc:`expect`.

.. py:function:: log(message, *, level="info")

   Write to the job's log. ``nauto.log.debug``, ``nauto.log.info``,
   ``nauto.log.warning`` and ``nauto.log.error`` log at their level.

.. autofunction:: secret
.. autofunction:: each

Workflows and data
------------------

.. autofunction:: load
.. autofunction:: loads
.. autofunction:: load_rows
