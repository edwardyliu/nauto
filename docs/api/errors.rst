Errors
======

.. currentmodule:: nauto

Every error nauto raises is a :class:`NautoError` with a ``code``, a one-line
``message``, a ``hint`` that says what to do, and ``details``. :doc:`/reference/errors`
lists the codes.

.. autoclass:: NautoError
   :members:

.. autoclass:: ErrorCode
   :members:
   :undoc-members:

.. autoexception:: ActionError
.. autoexception:: BrowserCrashedError
.. autoexception:: BrowserLaunchError
.. autoexception:: CheckError
.. autoexception:: ConfigError
.. autoexception:: InputError
.. autoexception:: ParseError
.. autoexception:: PolicyViolationError
.. autoexception:: ScriptError
.. autoexception:: SessionError
.. autoexception:: TaskFailedError
.. autoexception:: TemplateError
.. autoexception:: TimeoutError
.. autoexception:: UnsupportedError
.. autoexception:: TaskCancelledError
