"""What the local demo starts with. All of it is made up and says so.

In English. Chinese memories and questions work as well; the tests bring their own.
"""

from __future__ import annotations

NOTICE = "Synthetic sample, not a real record"
AGENT = "notes-agent"  # has written claims and asks for access, so that both can be seen
AGENT_PROVIDER = "provider:sample-notes"  # nobody: this agent has no model behind it
AGENT_PURPOSE = "project handover"
SCOPE = "project:demo"

# scope, kind, title, body, occurred_at; written by the owner
OWNED = (
    (SCOPE, "project_context", "Handover scope",
     "The handover covers storage, backups and documentation. The person on duty signs off"
     " each part.", "2026-12-21T10:00:00+08:00"),
    (SCOPE, "goal", "January goal",
     "Finish one recovery drill by the end of January and write down the steps.",
     "2026-12-22T09:30:00+08:00"),
    ("personal", "preference", "Afternoon tea", "Only oolong tea in the afternoon, no sugar.",
     "2026-12-18T15:00:00+08:00"),
    ("personal", "event", "Library book",
     "Borrowed \"An Illustrated Guide to Garden Plants\" from the library, due back by January 12.",
     "2026-12-20T17:20:00+08:00"),
    ("personal", "fact", "Spare key",
     "The spare key is in the blue box on the second shelf of the bookcase.",
     "2026-12-15T20:00:00+08:00"),
)  # fmt: skip
REQUESTED = "January goal"  # the agent asks to read this one

# kind, title, body, assertion; claims of the agent that the owner brings along in a bundle.
# Agents cannot write any more, but such claims are in people's databases, and look like this.
CLAIMED = (
    ("decision", "Storage plan",
     "The project decided to use local storage and no cloud database.", "agent_claim"),
    ("project_context", "Backup frequency",
     "One backup every night at two, and seven are kept.", "agent_claim"),
    ("fact", "Launch date", "Judging by the progress, the launch may be in February.",
     "inference"),
)  # fmt: skip
