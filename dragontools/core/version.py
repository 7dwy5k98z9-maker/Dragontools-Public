# -*- coding: utf-8 -*-
"""Zentrale Versionsdefinition fuer Dragon Tools.

Dieses Modul ist absichtlich frei von Qt- und Runtime-Abhaengigkeiten, damit
Einstiegspunkt, Builder, Release-Validator und GUI dieselbe Versionsquelle
verwenden koennen, ohne Seiteneffekte zu importieren.
"""
from __future__ import annotations

APP_VERSION = "10.0.5"
APP_VERSION_MAJOR = 10
APP_VERSION_LABEL = f"V{APP_VERSION}"
APP_BUILD_NAME = f"DragonToolsV{APP_VERSION}"
