API reference
=============

Client
------

.. autoclass:: pyagrifood.AgrifoodClient
   :members:
   :undoc-members:
   :show-inheritance:

Cache
-----

.. data:: pyagrifood.DEFAULT_CACHE_DIR

   Default ``cache_dir``: cache in ``~/.cache/pyagrifood``.

   The home directory is resolved when the client is constructed, not at import.
   Pass ``cache_dir=None`` (or ``""``) instead to turn the on-disk cache off.
   The sentinel comes from `wrapkit <https://github.com/hmorao95/wrapkit>`_.

Datasets
--------

.. autoclass:: pyagrifood.Dataset
   :no-members:

.. autoclass:: pyagrifood.Measure
   :no-members:

.. autoclass:: pyagrifood.CodeList
   :no-members:

``pyagrifood.DATASETS`` maps each key (``cereals``, ``beef``, ``pigmeat``,
``dairy``, ..., ``cereals_production``, ...) to its
:class:`~pyagrifood.Dataset`; :meth:`~pyagrifood.AgrifoodClient.prices`,
:meth:`~pyagrifood.AgrifoodClient.production`, the writers,
:meth:`~pyagrifood.AgrifoodClient.update_csv` and
:meth:`~pyagrifood.AgrifoodClient.new_observations` take these keys, and
:meth:`~pyagrifood.AgrifoodClient.datasets` lists them.

Constants
---------

.. data:: pyagrifood.MEMBER_STATES

   Member-state codes as the API spells them (Greece is ``EL``), plus the
   ``EU`` and ``EU+UK`` aggregates.

.. data:: pyagrifood.BASE_URL

   Root of the API, ``https://api.tech.ec.europa.eu/agrifood/api``.

.. data:: pyagrifood.RATE_LIMIT

   The request limit every client keeps to: one request per second. The
   portal has a rate limiting policy but publishes no number, so this is the
   client's choice. All clients in a process share it.

Errors
------

.. autoexception:: pyagrifood.RateLimitError
   :no-members:

Command line
------------

.. autofunction:: pyagrifood.main
