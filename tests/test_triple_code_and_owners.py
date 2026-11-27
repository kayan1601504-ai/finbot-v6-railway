"""كود «٣ محاولات» + دعم أكتر من مالك للبوت."""
import asyncio
import os
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram.error import TelegramError

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEARNED_FILE", str(Path(tempfile.mkdtemp()) / "l.json"))

import bot
import db
import subscription_texts as st

PRIMARY = 111
CO_OWNER = 222
ENV_OWNER = 333
USER = 5


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db.init(str(tmp_path / "t.db"))
    db.touch_user(USER, "student", "student")
    monkeypatch.setattr(bot, "OWNER_CHAT_ID", PRIMARY)
    monkeypatch.setattr(bot, "EXTRA_OWNER_IDS", set())
    monkeypatch.setattr(bot, "DB_OWNER_IDS", set())
    return db


# ───────────────────────── كود ٣ محاولات ─────────────────────────

def test_triple_is_a_listed_code_type():
    assert "triple" in db.CODE_TYPES and db.CODE_TYPES["triple"] == "٣ محاولات"
    assert bot._GEN_ALIASES["3"] == bot._GEN_ALIASES["triple"] == "triple"


def test_triple_code_gives_exactly_three_paid_attempts(env):
    code = db.generate_code("triple")
    assert code.startswith("TRI-")
    with db._lock:                                   # المجانية اتصرفت قبل كده
        db._conn.execute("INSERT OR IGNORE INTO entitlements(tg_id) VALUES (?)", (USER,))
        db._conn.execute("UPDATE entitlements SET attempts_remaining=0 WHERE tg_id=?", (USER,))
        db._conn.commit()
    assert db.redeem_code(code, USER, "student") == {"ok": True, "code_type": "triple"}
    ent = db.get_entitlement(USER)
    assert ent["attempts_remaining"] == 3 and ent["paid_attempts"] == 3
    assert db.has_priority(USER)                     # من غير طابور زي محاولة TRY

    kinds = []
    for _ in range(3):
        info = db.consume_attempt(USER, "qureo", "ANY-ACCOUNT")
        kinds.append((info["kind"], info["paid_remaining"]))
    assert kinds == [("single_paid", 2), ("single_paid", 1), ("single_paid", 0)]
    assert db.consume_attempt(USER, "qureo", "ANY-ACCOUNT")["consumed"] is False
    assert db.redeem_code(code, USER, "student") == {"ok": False, "reason": "used"}   # الكود مرة واحدة


def test_triple_codes_stack_with_single_codes(env):
    with db._lock:
        db._conn.execute("INSERT OR IGNORE INTO entitlements(tg_id) VALUES (?)", (USER,))
        db._conn.execute("UPDATE entitlements SET attempts_remaining=0 WHERE tg_id=?", (USER,))
        db._conn.commit()
    db.redeem_code(db.generate_code("triple"), USER)
    db.redeem_code(db.generate_code("single"), USER)
    assert db.get_entitlement(USER)["paid_attempts"] == 4


def test_bulk_generation_uses_the_triple_prefix(env):
    codes = db.generate_codes_bulk("triple", 5)
    assert len(codes) == 5 and all(c.startswith("TRI-") for c in codes)
    assert len(db.get_codes("triple", 50)) == 5


def test_redeem_message_for_triple():
    text = st.redeem_success_text("triple", {"paid_attempts": 3})
    assert "٣ محاولات" in text and "VIP" not in text.split("مميزات")[0]


def test_admin_codes_menu_has_a_triple_button(env):
    async def scenario():
        q = SimpleNamespace(
            from_user=SimpleNamespace(id=PRIMARY), answer=AsyncMock(),
            message=SimpleNamespace(reply_html=AsyncMock()),
        )
        await bot.on_admin_codes(SimpleNamespace(callback_query=q), SimpleNamespace())
        return q.message.reply_html.await_args.kwargs["reply_markup"]

    markup = asyncio.run(scenario())
    callbacks = [b.callback_data for row in markup.inline_keyboard for b in row]
    assert "admin_codes_triple" in callbacks


def test_admin_triple_category_can_generate_a_code(env):
    async def scenario():
        q = SimpleNamespace(
            data="admin_code_generate_triple", from_user=SimpleNamespace(id=PRIMARY), answer=AsyncMock(),
            message=SimpleNamespace(reply_html=AsyncMock()),
        )
        await bot.on_admin_code_generate(SimpleNamespace(callback_query=q), SimpleNamespace())
        return q.message.reply_html.await_args

    call = asyncio.run(scenario())
    assert "٣ محاولات" in call.args[0] and "TRI-" in call.args[0]
    callbacks = [b.callback_data for row in call.kwargs["reply_markup"].inline_keyboard for b in row]
    assert "admin_codes_triple" in callbacks


# ───────────────────────── أكتر من مالك ─────────────────────────

def test_parse_ids_accepts_comma_separated_owners():
    assert bot._parse_ids("111,222 333;111") == [111, 222, 333]
    assert bot._parse_ids("") == [] and bot._parse_ids("0") == []
    with pytest.raises(RuntimeError):
        bot._parse_ids("abc")


def test_every_owner_is_an_admin(env, monkeypatch):
    monkeypatch.setattr(bot, "EXTRA_OWNER_IDS", {ENV_OWNER})
    bot.DB_OWNER_IDS.add(CO_OWNER)
    assert bot.owner_ids() == (PRIMARY, ENV_OWNER, CO_OWNER)
    for uid in (PRIMARY, ENV_OWNER, CO_OWNER):
        assert bot._is_admin(uid) and bot.is_owner(uid) and bot.is_vip_user(uid)
    assert not bot._is_admin(USER) and not bot.is_owner(0)
    assert bot.is_primary_owner(PRIMARY) and not bot.is_primary_owner(CO_OWNER)


def test_notify_owners_reaches_everyone_even_if_one_fails(env):
    bot.DB_OWNER_IDS.update({CO_OWNER, ENV_OWNER})
    sent = []

    async def send(chat_id, text, **kw):
        if chat_id == CO_OWNER:
            raise TelegramError("blocked")
        sent.append(chat_id)

    tg = SimpleNamespace(send_message=send)
    count = asyncio.run(bot.notify_owners(tg, "hi"))
    assert count == 2 and sorted(sent) == [PRIMARY, ENV_OWNER]


def _cmd(uid, *args):
    msg = SimpleNamespace(reply_html=AsyncMock(), reply_text=AsyncMock())
    update = SimpleNamespace(message=msg, effective_user=SimpleNamespace(id=uid))
    tg = MagicMock()
    tg.send_message = AsyncMock()
    ctx = SimpleNamespace(args=list(args), application=SimpleNamespace(bot=tg))
    return update, ctx, msg, tg


def test_primary_owner_adds_and_removes_a_co_owner(env):
    update, ctx, msg, tg = _cmd(PRIMARY, str(CO_OWNER))
    asyncio.run(bot.on_addowner_cmd(update, ctx))
    assert CO_OWNER in bot.DB_OWNER_IDS and bot.is_owner(CO_OWNER)
    assert db.get_setting(bot.OWNERS_SETTING) == str(CO_OWNER)      # بيتحفظ بعد إعادة التشغيل
    assert tg.send_message.await_args.args[0] == CO_OWNER            # المالك الجديد اتبلّغ

    bot.DB_OWNER_IDS.clear()
    bot._load_db_owners()                                            # زي إعادة التشغيل
    assert bot.is_owner(CO_OWNER)

    update, ctx, msg, tg = _cmd(PRIMARY, str(CO_OWNER))
    asyncio.run(bot.on_delowner_cmd(update, ctx))
    assert not bot.is_owner(CO_OWNER) and db.get_setting(bot.OWNERS_SETTING) == ""


def test_co_owner_cannot_add_owners_and_strangers_are_ignored(env):
    bot.DB_OWNER_IDS.add(CO_OWNER)
    update, ctx, msg, _tg = _cmd(CO_OWNER, "999")
    asyncio.run(bot.on_addowner_cmd(update, ctx))
    assert 999 not in bot.DB_OWNER_IDS and "الأساسي" in msg.reply_text.await_args.args[0]

    update, ctx, msg, _tg = _cmd(USER, "999")
    asyncio.run(bot.on_addowner_cmd(update, ctx))
    assert 999 not in bot.DB_OWNER_IDS
    msg.reply_text.assert_not_awaited()
    msg.reply_html.assert_not_awaited()


def test_primary_and_env_owners_cannot_be_deleted_from_the_bot(env, monkeypatch):
    monkeypatch.setattr(bot, "EXTRA_OWNER_IDS", {ENV_OWNER})
    update, ctx, msg, _tg = _cmd(PRIMARY, str(PRIMARY))
    asyncio.run(bot.on_delowner_cmd(update, ctx))
    assert bot.is_owner(PRIMARY)
    update, ctx, msg, _tg = _cmd(PRIMARY, str(ENV_OWNER))
    asyncio.run(bot.on_delowner_cmd(update, ctx))
    assert bot.is_owner(ENV_OWNER) and ".env" in msg.reply_text.await_args.args[0]


def test_owner_notification_goes_to_all_owners(env):
    bot.DB_OWNER_IDS.add(CO_OWNER)
    tg = MagicMock()
    tg.send_message = AsyncMock()
    asyncio.run(bot.notify_admin_completion(
        SimpleNamespace(bot=tg), USER, "476329837", "qureo", "finished", 5, 2, 30.0, "x",
    ))
    assert sorted(c.args[0] for c in tg.send_message.await_args_list) == [PRIMARY, CO_OWNER]
