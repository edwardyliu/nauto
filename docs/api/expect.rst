Assertions
==========

.. currentmodule:: nauto

.. autofunction:: expect

.. currentmodule:: nauto.api.expect

On a page
---------

.. autoclass:: PageAssertions()
   :members:

On an element
-------------

.. autoclass:: ElementAssertions()
   :members:

In async code
-------------

``expect`` on an :class:`~nauto.AsyncPage` or :class:`~nauto.AsyncElement` returns the
same assertions as coroutines: ``await nauto.expect(page).to_have_title("Shop")``.

.. autoclass:: AsyncPageAssertions()
   :members:

.. autoclass:: AsyncElementAssertions()
   :members:
