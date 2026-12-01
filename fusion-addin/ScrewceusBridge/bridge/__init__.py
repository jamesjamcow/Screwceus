"""Screwceus bridge internals.

Modules without an ``adsk`` import (``config``, ``keys``, ``holes``, ``facts``, ``dispatcher``,
``server``, ``hints``, ``logsetup``, ``errors``) run under plain Python and are unit-tested.
``fusion_facts`` and ``addin`` need Fusion's ``adsk`` modules and only run inside Fusion.
"""

ADDIN_VERSION = "0.1.0"
