"""The integrated path: owner command, real adapters, real files, real database."""

from __future__ import annotations

import json
import re
import zipfile
from pathlib import Path

import anyio
import pytest

from hearth.adapters import portable
from hearth.contracts import PortableSnapshot
from hearth.transfer import SNAPSHOT_SCHEMAS
from tests.harness import stored
from tests.test_e2e import PROVIDER, PURPOSE, SCOPE, Lab, ok, refused


@pytest.fixture
def lab(tmp_path: Path) -> Lab:
    return start(tmp_path / "one")


def start(root: Path) -> Lab:
    root.mkdir()
    lab = Lab(root)
    lab.initialize()
    return lab


def write(root: Path, name: str, text: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def titles(lab: Lab) -> set[str]:
    return {row["title"] for row in lab.owner("memory-search")}


def state(lab: Lab, scratch: Path) -> dict:
    """Everything portable in a database, via the real export."""
    lab.owner("export", str(scratch))
    return portable.read_bundle(scratch).tables


def test_markdown_import_needs_owner_approval_and_resyncs(lab: Lab, tmp_path: Path):
    notes = tmp_path / "notes"
    # A Chinese file name, title and text: "decision", "Storage decision", "Use local storage".
    named, chinese = "\u51b3\u5b9a.md", "\u5b58\u50a8\u51b3\u5b9a"
    text = "\u91c7\u7528\u672c\u5730\u5b58\u50a8"
    write(notes, named, f"---\ntitle: {chinese}\nstatus: user_confirmed\n---\n{text}\n")
    write(notes, "sub/b.md", "# Second note\nText")
    write(notes, "gone.md", "# To be deleted\nText three")
    write(tmp_path, "outside.md", "OUTSIDE")
    (notes / "out.md").symlink_to(tmp_path / "outside.md")
    (notes / "in.md").symlink_to(notes / named)
    (notes / "dir").symlink_to(notes / "sub")
    (notes / "bad.md").write_bytes(b"\xff\xfe")

    done = lab.command("import-markdown", "notes")
    assert done.returncode == 1 and "forbidden" in done.stderr
    _, agent = lab.agent("agent-a")
    authorize = ("source-authorize", "notes", str(notes), "--scope", SCOPE)
    for command in (authorize, ("import-markdown", "notes")):
        done = lab.command(*command, credential=agent)
        assert done.returncode == 1 and "unauthenticated" in done.stderr
    assert titles(lab) == set()

    lab.owner(*authorize)
    first = lab.owner("import-markdown", "notes")
    assert (first["created"], first["updated"]) == (3, 0)
    assert {item["source_uri"]: item["code"] for item in first["issues"]} == {
        "bad.md": "invalid_utf8",
        "dir": "symlink_rejected",
        "in.md": "symlink_rejected",
        "out.md": "symlink_escape",
    }
    assert titles(lab) == {chinese, "Second note", "To be deleted"}
    assert {row["assertion_status"] for row in lab.owner("memory-search")} == {"unverified_import"}
    assert lab.owner("import-markdown", "notes")["unchanged"] == 3

    write(notes, "sub/b.md", "# Second note\nChanged text")
    (notes / "gone.md").unlink()
    second = lab.owner("import-markdown", "notes")
    assert (second["updated"], second["unchanged"], second["missing"]) == (1, 1, 1)
    changed = lab.owner("memory-search", "--query", "changed")[0]
    assert (changed["version"], changed["evidence"]) == (2, "notes/sub/b.md")
    assert "To be deleted" in titles(lab)  # a missing file is reported, never deleted for the owner

    lab.owner("memory-delete", changed["memory_id"])
    third = lab.owner("import-markdown", "notes")
    assert (third["created"], third["blocked_by_deletion"]) == (0, 1)
    assert "Second note" not in titles(lab)

    lab.owner("source-revoke", "notes")
    assert lab.command("import-markdown", "notes").returncode == 1


def test_authorized_root_replaced_by_a_link_is_refused(lab: Lab, tmp_path: Path):
    notes, other = tmp_path / "notes", tmp_path / "other"
    write(notes, "a.md", "approved")
    write(other, "b.md", "never approved")
    lab.owner("source-authorize", "notes", str(notes), "--scope", SCOPE)
    notes.rename(tmp_path / "old")
    notes.symlink_to(other)
    assert lab.command("import-markdown", "notes").returncode == 1
    assert titles(lab) == set()


def populate(lab: Lab, tmp_path: Path) -> tuple[str, str, Path]:
    """Imported note, confirmed two-version memory, live and revoked grants, tombstone."""
    notes = tmp_path / "notes"
    write(notes, "a.md", "---\ntags: [one, two]\n---\n# Note\nText")
    lab.owner("source-authorize", "notes", str(notes), "--scope", SCOPE)
    lab.owner("import-markdown", "notes")
    agent_id, credential = lab.agent("agent-b")
    base = ("--kind", "decision", "--title", "Decision", "--body-file", "-")
    memory = lab.owner("memory-add", "--scope", SCOPE, *base, stdin="First version")["memory_id"]
    lab.owner("memory-update", memory, "--expected-version", "1", *base, stdin="Second version")
    grant = (
        "--agent", agent_id, "--memory", memory, "--version", "2", "--field", "body",
        "--purpose", PURPOSE, "--expires-in", "3600",
    )  # fmt: skip
    lab.approve(*grant)
    _, revoked = lab.approve(*grant)
    lab.owner("grant-revoke", revoked)
    dead = lab.owner("memory-add", "--scope", SCOPE, *base, stdin="Deleted")["memory_id"]
    lab.owner("memory-delete", dead)
    return memory, dead, credential


def test_round_trip_into_an_empty_database(lab: Lab, tmp_path: Path):
    memory, dead, credential = populate(lab, tmp_path)
    bundle = tmp_path / "export.zip"
    lab.owner("export", str(bundle))
    assert bundle.stat().st_mode & 0o777 == 0o600
    assert lab.command("export", str(bundle)).returncode == 1  # never overwrites

    with zipfile.ZipFile(bundle) as archive:
        raw = b"".join(archive.read(name) for name in archive.namelist())
    for path in (credential, lab.owner_file):
        assert path.read_bytes().strip() not in raw
    assert b'token_hash"' not in raw and b"hearth_agent_" not in raw
    names = {item["name"] for item in json.loads(raw[raw.index(b"{") :].split(b"\n")[0])["tables"]}
    assert names == set(SNAPSHOT_SCHEMAS[1])

    copy = start(tmp_path / "two")
    report = copy.owner("import", str(bundle))
    assert (report["created"], report["inactive_grants"]) == (2, 2)
    before, after = portable.read_bundle(bundle).tables, state(copy, tmp_path / "again.zip")
    assert before["tombstones"] == after["tombstones"]
    assert [row["value"] for row in after["tombstones"]] == [dead]
    for table in ("agents", "memories", "sources", "source_revisions"):
        assert before[table] == after[table], table
    changed = {"asserted_status"}
    for old, new in zip(before["memory_versions"], after["memory_versions"], strict=True):
        assert {k for k in old if old[k] != new[k]} <= changed
        assert new["asserted_status"] == "unverified_import"
    assert {row["state"] for row in after["grants"]} == {"imported_inactive"}
    assert {row["approved_at"] for row in copy.owner("grants")} == {None}
    history = copy.owner("memory-history", memory)
    assert [row["body"] for row in history] == ["First version", "Second version"]
    # The old credential means nothing here.
    done = copy.command("grants", credential=credential)
    assert "unauthenticated" in done.stderr

    # Only a new agent and new approvals, both of them, give access again.
    new_id, new_credential = copy.agent("agent-new")
    read = {"memory_id": memory, "version": 2, "fields": ["body"], "purpose": PURPOSE}

    async def attempt(check) -> dict:
        async with copy.session(new_credential) as client:
            return await check(client, "memory_get", **read)

    anyio.run(attempt, refused)
    terms = (
        "--agent", new_id, "--memory", memory, "--version", "2", "--field", "body",
        "--purpose", PURPOSE, "--expires-in", "60",
    )  # fmt: skip
    copy.approve(*terms)
    anyio.run(attempt, refused)  # reading alone
    copy.approve(*terms, "--action", "disclose", "--recipient", PROVIDER)
    assert anyio.run(attempt, ok)["fields"] == {"body": "Second version"}


def test_deleted_record_does_not_return_from_an_old_bundle(lab: Lab, tmp_path: Path):
    memory, _, _ = populate(lab, tmp_path)
    bundle = tmp_path / "old.zip"
    lab.owner("export", str(bundle))
    lab.owner("memory-delete", memory)
    report = lab.owner("import", str(bundle))
    assert (report["created"], report["blocked_by_deletion"]) == (0, 1)
    assert lab.command("memory-get", memory).returncode == 1


def test_tampered_bundle_leaves_the_database_unchanged(lab: Lab, tmp_path: Path):
    populate(lab, tmp_path)
    bundle = tmp_path / "export.zip"
    lab.owner("export", str(bundle))
    copy = start(tmp_path / "two")
    before = stored(copy.db)
    with zipfile.ZipFile(bundle) as archive:
        entries = {name: archive.read(name) for name in archive.namelist()}
    for name in entries:
        broken = tmp_path / f"broken-{name.replace('/', '-')}.zip"
        data = re.sub(rb"[0-9]", b"7", entries[name], count=40) or b"{}\n"
        assert data != entries[name]
        with zipfile.ZipFile(broken, "w") as archive:
            for key, value in entries.items():
                archive.writestr(key, data if key == name else value)
        assert copy.command("import", str(broken)).returncode == 1
        assert stored(copy.db) == before, name


def _resealed(damage):
    """A bundle whose checksums are all valid but whose rows are hostile."""

    def build(tables: dict, path: Path) -> None:
        damage(tables)
        portable.write_bundle(PortableSnapshot(1, "2027-01-01T00:00:00Z", tables), path)

    return build


@pytest.mark.parametrize(
    "build",
    [
        _resealed(lambda t: t["agents"][0].update(token_hash="0" * 64)),
        _resealed(lambda t: t["grants"][0].update(approved_at="2027-01-01T00:00:00Z")),
        _resealed(lambda t: t.update(owners=[])),
        _resealed(lambda t: t.pop("tombstones")),
        _resealed(lambda t: t["memory_versions"][-1].update(kind="grant")),
    ],
    ids=["token-column", "approval-column", "unknown-table", "missing-table", "bad-last-row"],
)
def test_resealed_hostile_rows_are_rejected_whole(lab: Lab, tmp_path: Path, build):
    populate(lab, tmp_path)
    tables = state(lab, tmp_path / "good.zip")
    build(tables, tmp_path / "bad.zip")
    copy = start(tmp_path / "two")
    before = state(copy, tmp_path / "before.zip")
    done = copy.command("import", str(tmp_path / "bad.zip"))
    assert done.returncode == 1 and "invalid_request" in done.stderr
    assert state(copy, tmp_path / "after.zip") == before


def test_adapter_denylist_matches_core_table_names():
    for name in SNAPSHOT_SCHEMAS[1]:
        portable._check_table_name(name)
    with pytest.raises(portable.BundleError):
        portable._check_table_name("credentials")
