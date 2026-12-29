"""friday-digest: curation -> newsletter.

A weekly cron agent that scans new arXiv papers, GitHub activity, and radar
feeds in your categories, diffs against your repo index, and produces one
Markdown digest — read Friday afternoon only. The public newsletter stage
unlocks after 4 consecutive cron-generated Friday digests.
"""

__version__ = "0.1.0"


class UserError(Exception):
    """An error caused by user input or environment, reported without traceback."""
