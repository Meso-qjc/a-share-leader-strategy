"""Offline A-share leader research using dated bars and verified theme membership."""

from .execution import IncompleteReplayInput, ReplayCosts
from .leader_entry_rules import explicit_article_entry
from .leader_patterns import detect_leader_patterns
from .models import Bar
from .strategy import run
from .v4 import VERSION as __version__

__all__ = ['run', 'Bar', 'ReplayCosts', 'IncompleteReplayInput', 'detect_leader_patterns',
           'explicit_article_entry']
