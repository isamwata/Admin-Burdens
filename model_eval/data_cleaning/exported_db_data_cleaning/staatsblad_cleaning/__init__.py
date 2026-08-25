"""Staatsblad corpus cleaning, language-routed.

`main.py` documents the entry point as

    from staatsblad_cleaning import StaatsbladCleaner

which needed this file to exist. Without it the directory resolved as an
implicit namespace package, which carries no attributes, so the documented
import failed and every caller reached into `staatsblad_cleaning.main` instead.
"""

from .main import LANG_PROFILES, LangProfile, StaatsbladCleaner

__all__ = ["StaatsbladCleaner", "LangProfile", "LANG_PROFILES"]
