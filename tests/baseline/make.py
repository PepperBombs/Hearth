"""Make the synthetic databases of the version before grants had declarations.

Not a test, and not needed to run any: it documents where ``core.sql`` and ``ember.sql`` come
from. Run it with the interpreter and in a checkout of commit 951ea03, which it imports:

    cd CHECKOUT && .venv/bin/python -P THIS_FILE OUTPUT_DIRECTORY

Everything goes through that version's own core process, sockets and Ember. Only the model is
scripted. ``ids.json`` names what was made. The real tokens are not kept: each stored hash is
replaced by the hash of ``sample-NAME``.

The harness of that commit wrote its three memories in Chinese. In the recorded files their
titles and bodies were later replaced by the English ones of the harness of today, together
with the two proposal digests, which that version's own code computes for the English texts.
A new run at that commit gives the Chinese texts again.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
from pathlib import Path

sys.path[:0] = [str(Path.cwd()), str(Path.cwd() / "src")]

from tests.ember_site import FIELDS, PURPOSE, EmberSite, search  # noqa: E402
from tests.harness import CoreProcess  # noqa: E402

LONG = 300 * 86_400
# Each chat and the memories its only answer used, in this order.
CHATS = {
    "plain": "", "single": "S", "pair": "PQ", "erased": "R", "mixed_last": "MN",
    "mixed_first": "NM", "renewed": "T", "twice": "U",
}  # fmt: skip


def build(site: EmberSite) -> dict[str, object]:
    call = site.owner.call
    ids = {key: site.remember(f"TITLE_{key}", f"LOOKUP{key} SRC_{key}") for key in "SPQRMNTU"}
    grants = {key: site.allow(ids[key], duration_seconds=LONG) for key in ids}
    again = {"U": site.allow(ids["U"], duration_seconds=LONG)}  # as good as the first
    chats = {}
    for name, keys in CHATS.items():
        chats[name] = site.conversation()
        script = [lambda _, keys=keys: [search(f"LOOKUP{key}") for key in keys]] if keys else []
        answer = f"ANSWER_{name}" + "".join(f" SRC_{key}" for key in keys)
        assert site.say(chats[name], f"USER_{name}", *script, answer)[-1][0] == "done"
    site.revoke(grants["R"])
    assert site.messages(chats["erased"])[-1]["withheld"]
    site.ember.stop()
    site.store.close()
    site.revoke(grants["N"])  # Ember is off and does not learn it
    site.revoke(grants["T"])  # nor this, but here the owner approves again
    again["T"] = site.allow(ids["T"], duration_seconds=LONG)

    # Other agents, by what the owner had approved.
    read = {"memory_id": site.d, "version": 1, "fields": ["title", "body"],
            "purpose": site.PURPOSE, "duration_seconds": LONG}  # fmt: skip
    call("provider_add", {"recipient": "provider:x"})
    call("provider_add", {"recipient": "provider:y"})
    agents: dict[str, object] = {"ember": [site.ember_id, site.ember_token]}

    def agent(name: str, provider: str, **more: object) -> str:
        made = call("agent_add", {"name": name, "model_provider": provider, **more})
        agents[name] = [made["agent_id"], made["token"]]
        return str(made["agent_id"])

    def approve(who: str, *recipients: str) -> list[str]:
        made = []
        for party in recipients:
            action = "disclose" if party.startswith("provider:") else "read"
            terms = {**read, "agent_id": who, "action": action, "recipient": party}
            shown = call("grant_preview", terms)
            body = {"proposal": shown["proposal"], "digest": shown["digest"]}
            made.append(str(call("grant_approve", body)["grant_id"]))
        return made

    none = agent("reads-only", "none", write_scopes=[site.SCOPE])
    approve(none, f"agent:{none}")
    both = agent("both", "provider:x")
    kept = approve(both, f"agent:{both}", "provider:x")
    changed = agent("changed", "provider:x")
    approve(changed, f"agent:{changed}", "provider:x")
    for provider in ("provider:y", "provider:x"):
        call("agent_provider", {"agent_id": changed, "model_provider": provider})
    later = agent("approved-later", "provider:x")
    approve(later, f"agent:{later}")
    call("agent_provider", {"agent_id": later, "model_provider": "provider:y"})
    approve(later, "provider:y")

    # What was open at the time of the upgrade: a request, and previews already shown.
    asked = site.client("agent", str(agents["both"][1])).call(  # type: ignore[index]
        "access_request", {name: read[name] for name in ("memory_id", "version", "purpose")}
        | {"fields": ["evidence"]},
    )["access_request_id"]  # fmt: skip
    call("agent_add", {"name": "unused", "model_provider": "none"})
    previews = [
        call("grant_preview", {**read, "agent_id": both}),
        call("grant_preview", {**read, "agent_id": both, "action": "disclose",
                               "recipient": "provider:x"}),
        call("request_preview", {"access_request_id": asked}),
    ]  # fmt: skip
    return {
        "agents": agents,
        "memories": {**ids, "claim": site.d, "private": site.p}, "chats": chats,
        "ember_grants": grants, "ember_again": again, "both_grants": kept,
        "request": asked, "previews": previews,
        "ember_fields": FIELDS, "ember_purpose": PURPOSE, "purpose": site.PURPOSE,
    }  # fmt: skip


def sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def dump(path: Path) -> str:
    conn = sqlite3.connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        return "\n".join([*conn.iterdump(), f"PRAGMA user_version = {version};", ""])
    finally:
        conn.close()


def main() -> None:
    target = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="hearth-baseline-") as folder:
        site = EmberSite(Path(folder))
        try:
            ids = build(site)
            site.core.stop()
            tokens = {name: token for name, (_, token) in ids["agents"].items()}  # type: ignore[attr-defined]
            tokens["owner"] = site.owner_file.read_text().strip()
            text = dump(site.db)
            for name, token in tokens.items():
                text = text.replace(sha(token), sha(f"sample-{name}"))
            ids["agents"] = {name: made[0] for name, made in ids["agents"].items()}  # type: ignore[attr-defined]
            (target / "core.sql").write_text(text)
            (target / "ember.sql").write_text(dump(site.state / "ember.db"))
            (target / "ids.json").write_text(json.dumps(ids, indent=1, ensure_ascii=False) + "\n")
        finally:
            CoreProcess.kill_all()


if __name__ == "__main__":
    main()
