# SPDX-License-Identifier: GPL-2.0-or-later
"""Compatibility re-export shim for tests and scripts importing `mods_page` directly."""
from pages.mods_page import ModsPageMixin, convert_and_install_model, filter_mod_entries  # noqa: F401
