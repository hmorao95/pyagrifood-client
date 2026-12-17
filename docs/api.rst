API reference
=============

Every name below is also importable from :mod:`pyagrifood` itself.

Client (``pyagrifood.client``)
------------------------------

.. autoclass:: pyagrifood.client.AgrifoodClient
   :members:
   :undoc-members:
   :show-inheritance:
   :exclude-members: distribution, project_url, default_base_url,
      default_timeout, rate_limit, default_rate, throttle_key, retry_policy,
      logger, error_class, key_env, key_params, key_required,
      key_header, missing_key_message, response_encoding, default_cache_ttl,
      force_user_agent

Datasets (``pyagrifood.models``, ``pyagrifood.datasets``)
---------------------------------------------------------

.. autoclass:: pyagrifood.models.Dataset
   :no-members:

.. autoclass:: pyagrifood.models.Measure
   :no-members:

.. autoclass:: pyagrifood.models.CodeList
   :no-members:

``pyagrifood.datasets.DATASETS`` maps each key (``cereals``, ``beef``, ``pigmeat``,
``dairy``, ..., ``cereals_production``, ...) to its
:class:`~pyagrifood.models.Dataset`; :meth:`~pyagrifood.client.AgrifoodClient.prices`,
:meth:`~pyagrifood.client.AgrifoodClient.production`, the writers,
:meth:`~pyagrifood.client.AgrifoodClient.update_csv` and
:meth:`~pyagrifood.client.AgrifoodClient.new_observations` take these keys, and
:meth:`~pyagrifood.client.AgrifoodClient.datasets` lists them.

Constants (``pyagrifood.client``, ``pyagrifood.datasets``)
----------------------------------------------------------

.. data:: pyagrifood.datasets.MEMBER_STATES

   Member-state codes as the API spells them (Greece is ``EL``), plus the
   ``EU`` and ``EU+UK`` aggregates.

.. data:: pyagrifood.client.BASE_URL

   Root of the API, ``https://api.tech.ec.europa.eu/agrifood/api``.

.. data:: pyagrifood.client.RATE_LIMIT

   The request limit every client keeps to: one request per second. The
   portal has a rate limiting policy but publishes no number, so this is the
   client's choice. All clients in a process share it.

Errors (``pyagrifood.exceptions``)
----------------------------------

.. autoexception:: pyagrifood.exceptions.RateLimitError
   :no-members:

Command line (``pyagrifood.cli``)
---------------------------------

.. autofunction:: pyagrifood.cli.main

.. autofunction:: pyagrifood.cli.cli
