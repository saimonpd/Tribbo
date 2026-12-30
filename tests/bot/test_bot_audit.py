"""Auditoría: qué se guarda de cada acción y cómo se pone al día el bot."""

import json
from datetime import UTC, datetime, timedelta

import discord
import pytest
from discord import AuditLogAction as Action
from fakes import (
    ALERTS_ROLE,
    BOT,
    CHANNEL,
    MODERATOR,
    OTHER_GUILD,
    OTHER_ROLE,
    WELCOME_ROLE,
    http_error,
)

from tribbo.bot import audit, stats, tasks


def change(key, old=None, new=None):
    values = {"old_value": old, "new_value": new}
    return {"key": key} | {name: value for name, value in values.items() if value is not None}


def roles(key, *role_ids):
    return change(key, new=[{"id": str(role_id), "name": "Antiguo"} for role_id in role_ids])


def saved_ids(api):
    return sorted(api.audit)


def ids(*entries):
    return sorted(int(entry["id"]) for entry in entries)


CHANNEL_DETAILS = {"channel": "bienvenida", "channel_id": str(CHANNEL)}
RULE = {
    "auto_moderation_rule_name": "Insultos",
    "auto_moderation_rule_trigger_type": "1",
    "channel_id": str(CHANNEL),
}

CASES = [
    (Action.ban, {"reason": "spam"}, "ban", {"reason": "spam"}),
    (Action.ban, {"reason": "x\x00" * 400}, "ban", {"reason": "x" * 300}),
    (Action.unban, {}, "unban", {}),
    (Action.kick, {}, "kick", {}),
    (
        Action.member_role_update,
        {"changes": [roles("$add", OTHER_ROLE), roles("$remove", 12345)]},
        "member_role_update",
        {"added_roles": ["VIP"], "removed_roles": ["Antiguo"]},
    ),
    (
        Action.message_delete,
        {"options": {"channel_id": str(CHANNEL), "count": "3"}},
        "message_delete",
        {"count": 3} | CHANNEL_DETAILS,
    ),
    (
        Action.message_bulk_delete,
        {"target_id": str(CHANNEL), "options": {"count": "40"}},
        "message_bulk_delete",
        {"count": 40} | CHANNEL_DETAILS,
    ),
    (
        Action.role_create,
        {"changes": [change("name", new="Nuevo"), change("color", new=3)]},
        "role_create",
        {"name": "Nuevo"},
    ),
    (
        Action.role_update,
        {
            "target_id": str(OTHER_ROLE),
            "changes": [change("permissions", "0", "8"), change("color", 1, 2)],
        },
        "role_update",
        {"name": "VIP", "changed": ["color", "permissions"]},
    ),
    (
        Action.channel_update,
        {"changes": [change("name", "viejo", "nuevo"), change("topic", "a", "b")]},
        "channel_update",
        {"name": "nuevo", "old_name": "viejo", "changed": ["name", "topic"]},
    ),
    (
        Action.channel_delete,
        {"changes": [change("name", old="viejo")]},
        "channel_delete",
        {"name": "viejo"},
    ),
    (
        Action.automod_rule_update,
        {
            "changes": [
                change("name", "Insultos", "Tacos"),
                {"key": "$add_keyword_filter", "new_value": ["palabra-fea"]},
            ]
        },
        "automod_rule_update",
        {"name": "Tacos", "old_name": "Insultos", "changed": ["name", "trigger"]},
    ),
    (
        Action.automod_block_message,
        {"options": RULE},
        "automod_block_message",
        {"rule": "Insultos"} | CHANNEL_DETAILS,
    ),
    (
        Action.automod_quarantine_user,
        {"options": RULE | {"channel_id": ""}},
        "automod_quarantine_user",
        {"rule": "Insultos"},
    ),
]


@pytest.mark.parametrize(("discord_action", "fields", "action", "details"), CASES)
async def test_what_is_saved(
    server, api, clock, make_entry, discord_action, fields, action, details
):
    entry = make_entry(1, discord_action, **fields)
    server.moderate(entry)
    await clock.advance(0)
    [saved] = api.audit.values()
    assert (saved["action"], saved["details"]) == (action, details)
    assert saved["discord_entry_id"] == entry["id"]
    assert (saved["actor_id"], saved["target_id"]) == (str(MODERATOR), entry["target_id"])


async def test_timeouts_are_their_own_action(server, api, clock, make_entry):
    key = "communication_disabled_until"
    start = make_entry(1, Action.member_update)
    until = discord.utils.snowflake_time(int(start["id"])) + timedelta(minutes=5)
    server.moderate(start | {"changes": [change(key, new=until.isoformat())]})
    end = make_entry(2, Action.member_update, changes=[change(key, old=until.isoformat())])
    server.moderate(end)
    await clock.advance(0)
    first, second = (api.audit[int(entry["id"])] for entry in (start, end))
    assert first["action"] == "timeout"
    assert first["details"] == {"until": until.isoformat(), "duration_seconds": 300}
    assert (second["action"], second["details"]) == ("timeout_remove", {})


async def test_other_actions_are_not_saved(server, api, clock, make_entry):
    server.moderate(make_entry(1, Action.member_update, changes=[change("nick", "a", "b")]))
    server.moderate(make_entry(2, Action.emoji_create, changes=[change("name", new="a")]))
    server.moderate(make_entry(3, Action.ban, action_type=9999))  # Discord añade acciones nuevas
    server.moderate(make_entry(4, Action.ban), guild=OTHER_GUILD)
    await clock.advance(0)
    assert api.audit == {}


@pytest.mark.parametrize(
    ("actor", "role", "is_saved"),
    [
        (BOT, WELCOME_ROLE, False),
        (BOT, ALERTS_ROLE, False),
        (BOT, OTHER_ROLE, True),  # el bot nunca da otros roles: algo raro pasa
        (MODERATOR, WELCOME_ROLE, True),
    ],
)
@pytest.mark.parametrize("key", ["$add", "$remove"])
async def test_own_role_changes(server, api, clock, make_entry, actor, role, is_saved, key):
    server.moderate(
        make_entry(1, Action.member_role_update, user_id=str(actor), changes=[roles(key, role)])
    )
    await clock.advance(0)
    assert bool(api.audit) == is_saved


async def test_first_start_does_not_import_history(server, api, clock, make_entry):
    server.moderate(make_entry(-60, Action.ban), live=False)
    server.connect()
    await clock.advance(0)
    assert server.audit_requests == 1
    assert api.audit == {}


async def test_restart_catches_up_without_duplicates(start_bot, api, clock, make_entry):
    first = await start_bot()
    seen = make_entry(-60, Action.ban)
    first.moderate(seen)
    await clock.advance(0)
    await first.bot.close()

    second = await start_bot()
    missed = [make_entry(-minutes, Action.kick) for minutes in (30, 20, 10)]
    second.audit_log = [make_entry(-90, Action.ban), seen, *missed]
    second.connect()
    # Llega antes de ponerse al día: no puede tapar las que faltan.
    new = make_entry(1, Action.ban)
    second.moderate(new)
    await clock.advance(0)
    assert list(api.audit) == ids(seen, *missed, new)  # en orden y sin la de hace 90 minutos

    posts = api.calls.count("/internal/audit")
    second.state.dispatch("resumed")
    await clock.advance(0)
    assert api.calls.count("/internal/audit") == posts


async def test_nothing_is_lost_while_the_api_is_down(server, api, clock, make_entry):
    before = make_entry(1, Action.ban)
    server.moderate(before)
    await clock.advance(0)
    api.down = True
    missed = [make_entry(minutes, Action.kick) for minutes in (2, 3, 4)]
    for entry in missed:
        server.moderate(entry)
    await clock.advance(1000)
    assert saved_ids(api) == ids(before)
    # Las esperas de otras funciones del bot.
    others = {tasks.POLL_SECONDS, stats.EVERY_SECONDS, stats.RETRY_SECONDS}
    waits = [wait for wait in clock.waits if wait not in others]
    assert waits[:7] == [2, 10, 30, 120, 300, 300, 300]

    api.down = False
    await clock.advance(300)
    assert saved_ids(api) == ids(before, *missed)


async def test_a_rejected_entry_does_not_block_the_rest(server, api, clock, make_entry, caplog):
    bad, good = make_entry(1, Action.ban, reason="privado"), make_entry(2, Action.ban)
    api.rejected.add(bad["id"])
    server.moderate(bad)
    server.moderate(good)
    await clock.advance(0)
    assert saved_ids(api) == ids(good)
    assert bad["id"] in caplog.text
    assert "privado" not in caplog.text


async def test_an_entry_that_cannot_be_read_does_not_block_the_rest(
    server, api, clock, make_entry, caplog
):
    server.moderate(make_entry(1, Action.message_delete))  # sin los datos del canal
    good = make_entry(2, Action.ban)
    server.moderate(good)
    await clock.advance(0)
    assert saved_ids(api) == ids(good)
    assert "descartada" in caplog.text


async def test_discord_failing_is_retried(server, api, clock, make_entry):
    missed = make_entry(1, Action.ban)
    server.moderate(missed, live=False)
    server.audit_error = http_error(discord.DiscordServerError, 503, 0)
    server.connect()
    await clock.advance(0)
    assert api.audit == {}
    server.audit_error = None
    await clock.advance(2)
    assert saved_ids(api) == ids(missed)


async def test_without_permission_it_warns_and_does_not_insist(server, clock, caplog):
    server.audit_error = http_error(discord.Forbidden, 403, 50013)
    server.connect()
    await clock.advance(1000)
    assert server.audit_requests == 1
    assert "no tiene permiso" in caplog.text


async def test_catch_up_has_a_limit(server, api, clock, make_entry, monkeypatch, caplog):
    monkeypatch.setattr(audit, "MAX_CATCH_UP", 2)
    entries = [make_entry(minutes, Action.ban) for minutes in (1, 2, 3)]
    server.audit_log = entries
    server.connect()
    await clock.advance(0)
    assert saved_ids(api) == ids(*entries[1:])
    assert "atrasadas" in caplog.text


async def test_nothing_private_is_sent(server, api, clock, make_entry):
    """Las palabras vetadas de AutoMod y el tema de un canal no salen de Discord."""
    server.moderate(
        make_entry(
            1,
            Action.automod_rule_create,
            changes=[
                change("name", new="Insultos"),
                change("trigger_type", new=1),
                change("trigger_metadata", new={"keyword_filter": ["palabra-fea"]}),
            ],
        )
    )
    server.moderate(make_entry(2, Action.channel_update, changes=[change("topic", "uno", "dos")]))
    await clock.advance(0)
    assert len(api.audit) == 2
    text = json.dumps(list(api.audit.values()))
    assert not any(word in text for word in ("palabra-fea", "uno", "dos"))


async def test_dates_have_timezone(server, api, clock, make_entry):
    entry = make_entry(1, Action.ban)
    server.moderate(entry)
    await clock.advance(0)
    created = datetime.fromisoformat(api.audit[int(entry["id"])]["created_at"])
    assert created == discord.utils.snowflake_time(int(entry["id"]))
    assert created.tzinfo == UTC
