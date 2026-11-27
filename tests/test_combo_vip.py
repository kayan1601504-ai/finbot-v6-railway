"""«الحل الشامل» لمشتركي VIP: صلاحية VIP بس، جمع بيانات الدخول، تشغيل المنصات ورا بعض، الخصم، والتقرير."""
import asyncio
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.setdefault("LEARNED_FILE", str(Path(tempfile.mkdtemp()) / "l.json"))

import bot
import combo
import db

OWNER = 999
VIP, WEEKLY, FREE, SINGLE = 1, 2, 3, 4


def _redeem(uid, code_type):
    assert db.redeem_code(db.generate_code(code_type), uid, "N")["ok"] is True


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db.init(str(tmp_path / "t.db"))
    for uid in (VIP, WEEKLY, FREE, SINGLE):
        db.touch_user(uid, f"user{uid}", "")
    _redeem(VIP, "vip")
    _redeem(WEEKLY, "vip_unlimited")
    _redeem(SINGLE, "single")
    monkeypatch.setattr(bot, "OWNER_CHAT_ID", OWNER)
    monkeypatch.setattr(bot, "COMBO_BILLING", "per_platform")
    return db


# ───────────────────────── منطق صرف (combo.py) ─────────────────────────

def test_billing_mode_defaults_to_per_platform():
    assert combo.billing_mode("") == "per_platform"
    assert combo.billing_mode("whatever") == "per_platform"
    assert combo.billing_mode("PER_COMBO") == "per_combo"


def test_one_login_is_shared_by_all_platforms():
    """الحل الشامل: كود وباسورد مرة واحدة لكل المنصات (ثقافة + Python + JavaScript)."""
    assert combo.cred_groups(("financial", "qureo", "javascript")) == (combo.SHARED_GROUP,)
    assert combo.cred_groups(("qureo", "javascript")) == (combo.SHARED_GROUP,)
    assert combo.cred_groups(("financial", "javascript")) == (combo.SHARED_GROUP,)


def test_the_four_requested_combos_exist():
    assert combo.COMBOS["all"]["platforms"] == ("financial", "qureo", "javascript")
    assert combo.COMBOS["fin_py"]["platforms"] == ("financial", "qureo")
    assert combo.COMBOS["fin_js"]["platforms"] == ("financial", "javascript")
    assert combo.COMBOS["qureo_both"]["platforms"] == ("qureo", "javascript")


def test_affordability_per_platform_and_per_combo():
    vip2 = {"ok": True, "kind": "vip", "remaining": 2}
    assert combo.affordability(vip2, combo.COMBOS["all"]["platforms"]) == (False, 3, 2)
    assert combo.affordability(vip2, combo.COMBOS["fin_py"]["platforms"]) == (True, 2, 2)
    assert combo.affordability(vip2, combo.COMBOS["all"]["platforms"], "per_combo") == (True, 1, 2)
    weekly = {"ok": True, "kind": "unlimited", "remaining": None}
    assert combo.affordability(weekly, combo.COMBOS["all"]["platforms"])[0] is True
    assert combo.affordability({"ok": False}, combo.COMBOS["all"]["platforms"])[0] is False
    assert combo.fitting_combos(vip2) == ["fin_py", "fin_js", "qureo_both"]


def test_build_steps_reuses_the_same_login_for_every_platform():
    creds = {combo.SHARED_GROUP: {"username": "ID", "password": "pw"}}
    steps = combo.build_steps(("financial", "qureo", "javascript"), creds)
    assert [(s["platform"], s["username"], s["password"]) for s in steps] == [
        ("financial", "ID", "pw"), ("qureo", "ID", "pw"), ("javascript", "ID", "pw"),
    ]


def _steps(platforms):
    creds = {combo.SHARED_GROUP: {"username": "ID", "password": "pw"}}
    return combo.build_steps(platforms, creds)


def _chain(platforms, statuses, **kw):
    order = []

    async def run_one(i, step):
        order.append(step["platform"])
        value = statuses[i]
        if isinstance(value, Exception):
            raise value
        return {"status": value}

    results = asyncio.run(combo.run_chain(_steps(platforms), run_one, **kw))
    return results, order


def test_chain_runs_all_platforms_in_order():
    results, order = _chain(("financial", "qureo", "javascript"), ["finished"] * 3)
    assert order == ["financial", "qureo", "javascript"]
    assert [r["status"] for r in results] == ["finished"] * 3


def test_chain_login_failure_skips_only_the_same_site():
    results, order = _chain(("financial", "qureo", "javascript"), ["login_failed", "finished", "finished"])
    assert order == ["financial", "qureo", "javascript"]            # حساب الثقافة المالية مالوش علاقة بـQureo
    results, order = _chain(("financial", "qureo", "javascript"), ["finished", "login_failed", "finished"])
    assert order == ["financial", "qureo"]                          # Python و JavaScript نفس الموقع
    assert results[2] == {"platform": "javascript", "group": combo.SHARED_GROUP, "status": "skipped", "reason": "login_failed"}


def test_chain_stop_skips_everything_after():
    results, order = _chain(("financial", "qureo", "javascript"), ["finished", "stopped", "finished"])
    assert order == ["financial", "qureo"]
    assert results[2]["status"] == "skipped" and results[2]["reason"] == "stopped"


def test_chain_abort_flag_checked_between_steps():
    flag = {"abort": False}

    async def run_one(i, step):
        flag["abort"] = True                        # المستخدم ضغط إيقاف أثناء أول منصة
        return {"status": "finished"}

    results = asyncio.run(combo.run_chain(_steps(("financial", "qureo")), run_one, should_abort=lambda: flag["abort"]))
    assert [r["status"] for r in results] == ["finished", "skipped"]


def test_chain_one_failure_does_not_block_the_next_platform():
    results, order = _chain(("financial", "qureo", "javascript"), ["stuck", RuntimeError("boom"), "finished"])
    assert order == ["financial", "qureo", "javascript"]
    assert [r["status"] for r in results] == ["stuck", "error", "finished"]


def test_chain_skips_when_subscription_no_longer_allows():
    results, order = _chain(
        ("financial", "qureo"), ["finished", "finished"],
        allowed=lambda i: "no_subscription" if i == 1 else None,
    )
    assert order == ["financial"] and results[1]["reason"] == "no_subscription"


def test_summary_text_reports_every_platform():
    results = [
        {"platform": "financial", "status": "finished", "questions": 40, "activities": 12, "elapsed": 61},
        {"platform": "qureo", "status": "login_failed"},
        {"platform": "javascript", "status": "skipped", "reason": "login_failed"},
    ]
    text = combo.summary_text(results, lambda s: f"{int(s)}s", 70)
    assert "وفيه ملاحظات" in text
    assert "الثقافة المالية" in text and "اكتملت" in text and "٤٠ سؤال" in text
    assert "الدخول فشل" in text and "اتخطّيت" in text
    assert "<b>١</b> من <b>٣</b>" in text
    done = combo.summary_text([{"platform": "financial", "status": "finished"}], str)
    assert "خلص الحل الشامل" in done and "ملاحظات" not in done


# ───────────────────────── الصلاحية (db) ─────────────────────────

def test_only_vip_pack_or_weekly_unlock_combo(env):
    assert db.combo_access(VIP) == {"ok": True, "kind": "vip", "remaining": 10}
    assert db.combo_access(WEEKLY) == {"ok": True, "kind": "unlimited", "remaining": None}
    assert db.combo_access(FREE)["ok"] is False          # مجاني
    assert db.combo_access(SINGLE)["ok"] is False        # محاولة مشتراة واحدة مش VIP


def test_expired_weekly_and_exhausted_pack_lose_access(env):
    with db._lock:
        db._conn.execute("UPDATE entitlements SET unlimited_until=? WHERE tg_id=?", (int(time.time()) - 5, WEEKLY))
        db._conn.execute("UPDATE entitlements SET vip_attempts_remaining=0 WHERE tg_id=?", (VIP,))
        db._conn.commit()
    assert db.combo_access(WEEKLY)["ok"] is False
    assert db.combo_access(VIP)["ok"] is False


# ───────────────────────── القوائم: الزرار للـVIP بس ─────────────────────────

def _callbacks(markup):
    return [b.callback_data for row in markup.inline_keyboard for b in row if b.callback_data]


def test_combo_button_shows_for_vip_weekly_and_owner_only(env):
    for uid in (VIP, WEEKLY, OWNER):
        assert "combo_menu" in _callbacks(bot.main_menu(0, uid)), uid
        assert "combo_menu" in _callbacks(bot.after_kb(uid)), uid
    for uid in (FREE, SINGLE, None):
        assert "combo_menu" not in _callbacks(bot.main_menu(0, uid)), uid
        assert "combo_menu" not in _callbacks(bot.after_kb(uid)), uid
    assert "combo_menu" not in _callbacks(bot.main_menu(0))           # الاستدعاء القديم من غير uid


def test_plain_menu_buttons_unchanged(env):
    assert _callbacks(bot.main_menu(0, FREE))[:3] == ["solve_financial", "solve_qureo", "solve_javascript"]


# ───────────────────────── تدفق كامل عبر البوت ─────────────────────────

def _app(tasks):
    tg = MagicMock()
    tg.send_message = AsyncMock(return_value=SimpleNamespace(message_id=1))
    tg.edit_message_text = AsyncMock()

    def create_task(coro, update=None):
        tasks.append(coro)

    app = SimpleNamespace(bot=tg, create_task=create_task)
    app.bot_data = {
        "sem": asyncio.Semaphore(bot.MAX_JOBS), "psem": asyncio.Semaphore(bot.PRIORITY_JOBS),
        "cancels": {}, "combos": {}, "waiting": 0, "normal_active": 0, "queue_closed": False,
        "entries": [], "qureo_entries": [], "javascript_entries": [],
    }
    return app


def _cb(uid, data):
    msg = SimpleNamespace(chat=SimpleNamespace(id=uid), reply_text=AsyncMock(), reply_html=AsyncMock())
    q = SimpleNamespace(
        from_user=SimpleNamespace(id=uid, full_name="n", username=None),
        data=data, answer=AsyncMock(), message=msg,
    )
    return SimpleNamespace(callback_query=q), msg


def _txt(uid, text):
    msg = SimpleNamespace(text=text, reply_text=AsyncMock(), reply_html=AsyncMock(), delete=AsyncMock())
    chat = SimpleNamespace(id=uid, send_message=AsyncMock())
    update = SimpleNamespace(
        message=msg, effective_chat=chat,
        effective_user=SimpleNamespace(id=uid, full_name="n", username=None),
    )
    return update, msg, chat


def _fake_engines(monkeypatch, outcomes=None):
    """outcomes: {platform: result dict}. بيسجّل مين اتنادى بإيه."""
    calls = []
    outcomes = outcomes or {}

    def core_run(username, password, entries, hook, cancel):
        calls.append(("financial", username, password))
        return dict(outcomes.get("financial", {"status": "finished", "last": "x", "questions": 7}))

    def qureo_run(username, password, entries, hook, cancel, a, b, course_id):
        platform = "javascript" if course_id == bot.JAVASCRIPT_COURSE_ID else "qureo"
        calls.append((platform, username, password))
        return dict(outcomes.get(platform, {"status": "finished", "last": "x", "questions": 3}))

    monkeypatch.setattr(bot.core, "run_job", core_run)
    monkeypatch.setattr(bot.qureo_engine, "run_job", qureo_run)
    return calls


async def _drive(app, ctx, uid, key, answers):
    """يمشي التدفق: يختار الباقة وبعدين يبعت (كود، باسورد) لكل مجموعة. يرجّع آخر رد."""
    update, _msg = _cb(uid, f"combo_{key}")
    await bot.on_combo_pick(update, ctx)
    for username, password in answers:
        assert ctx.user_data.get("state") == "await_combo_user"
        u, _m, _c = _txt(uid, username)
        await bot.on_text(u, ctx)
        assert ctx.user_data.get("state") == "await_combo_pass"
        u, m, chat = _txt(uid, password)
        await bot.on_text(u, ctx)
        m.delete.assert_awaited()                     # رسالة الباسورد اتمسحت


def _sent_texts(app):
    return [c.args[1] for c in app.bot.send_message.await_args_list]


def test_vip_menu_lists_four_combos(env):
    async def scenario():
        app = _app([])
        ctx = SimpleNamespace(application=app, user_data={})
        update, msg = _cb(VIP, "combo_menu")
        await bot.on_combo_menu(update, ctx)
        return msg.reply_html.await_args

    call = asyncio.run(scenario())
    assert "الحل الشامل" in call.args[0] and "١٠" in call.args[0]
    assert _callbacks(call.kwargs["reply_markup"])[:4] == [
        "combo_all", "combo_fin_py", "combo_fin_js", "combo_qureo_both",
    ]


def test_non_vip_is_refused_with_vip_message(env):
    async def scenario(uid):
        app = _app([])
        ctx = SimpleNamespace(application=app, user_data={})
        for data, handler in (("combo_menu", bot.on_combo_menu), ("combo_all", bot.on_combo_pick)):
            update, msg = _cb(uid, data)
            await handler(update, ctx)
            assert "لمشتركي VIP بس" in msg.reply_html.await_args.args[0]
            assert "combo" not in ctx.user_data
        return app

    asyncio.run(scenario(FREE))
    asyncio.run(scenario(SINGLE))


def test_not_enough_vip_balance_is_refused_and_suggests_smaller_combos(env):
    with db._lock:
        db._conn.execute("UPDATE entitlements SET vip_attempts_remaining=2 WHERE tg_id=?", (VIP,))
        db._conn.commit()

    async def scenario():
        app = _app([])
        ctx = SimpleNamespace(application=app, user_data={})
        update, msg = _cb(VIP, "combo_all")
        await bot.on_combo_pick(update, ctx)
        return ctx, msg

    ctx, msg = asyncio.run(scenario())
    text = msg.reply_html.await_args.args[0]
    assert "رصيدك مش كفاية" in text and "٣" in text and "٢" in text
    assert "ثقافة مالية + Python" in text                      # اللي يكفيه
    assert "combo" not in ctx.user_data


def test_full_flow_all_three_platforms_charges_three_attempts(env, monkeypatch):
    calls = _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "all", [("ID-1", "pw-all")])
        assert len(tasks) == 1 and "combo" not in ctx.user_data     # اتشغّل واتمسحت الجلسة
        await tasks[0]
        return app, ctx

    app, ctx = asyncio.run(scenario())
    assert calls == [
        ("financial", "ID-1", "pw-all"),
        ("qureo", "ID-1", "pw-all"),                                # نفس الكود والباسورد لكل المنصات
        ("javascript", "ID-1", "pw-all"),
    ]
    assert db.get_entitlement(VIP)["vip_attempts_remaining"] == 7
    assert db.get_username(VIP, "financial") == db.get_username(VIP, "qureo") == db.get_username(VIP, "javascript") == "ID-1"
    texts = _sent_texts(app)
    assert any("بدأ الحل الشامل" in t for t in texts)
    assert any("خلص الحل الشامل" in t and "<b>٣</b> من <b>٣</b>" in t for t in texts)
    assert not any("pw-all" in t for t in texts)  # الباسورد عمره ما بيتبعت
    assert app.bot_data["combos"] == {} and app.bot_data["cancels"] == {}


def test_final_report_comes_with_menu_buttons_and_steps_do_not_spam_them(env, monkeypatch):
    _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "qureo_both", [("QU-9", "pw")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    sends = app.bot.send_message.await_args_list
    report = [c for c in sends if "خلص الحل الشامل" in c.args[1]][0]
    assert "combo_menu" in _callbacks(report.kwargs["reply_markup"])
    step_msgs = [c for c in sends if "اكتملت الأنشطة" in c.args[1] or "اكتملت" in c.args[1] and "الحل الشامل" not in c.args[1]]
    assert all(c.kwargs.get("reply_markup") is None for c in step_msgs)


def test_progress_message_is_labelled_with_the_combo_step(env, monkeypatch):
    _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "fin_py", [("ID-1", "p1")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    edits = [c.args[0] for c in app.bot.edit_message_text.await_args_list]
    assert any("الحل الشامل — ٢ من ٢" in t and "Qureo Python" in t for t in edits)


def test_per_combo_billing_charges_one_attempt_total(env, monkeypatch):
    monkeypatch.setattr(bot, "COMBO_BILLING", "per_combo")
    _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "all", [("ID-1", "p1")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    assert db.get_entitlement(VIP)["vip_attempts_remaining"] == 9
    assert any("استخدمت" in t and "١</b> من <b>١٠" in t for t in _sent_texts(app))


def test_per_combo_charges_nothing_when_nothing_finished(env, monkeypatch):
    monkeypatch.setattr(bot, "COMBO_BILLING", "per_combo")
    _fake_engines(monkeypatch, {p: {"status": "login_failed"} for p in ("financial", "qureo", "javascript")})

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "all", [("ID-1", "p1")])
        await tasks[0]

    asyncio.run(scenario())
    assert db.get_entitlement(VIP)["vip_attempts_remaining"] == 10


def test_weekly_unlimited_runs_without_charging(env, monkeypatch):
    calls = _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, WEEKLY, "all", [("ID-1", "p1")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    assert [c[0] for c in calls] == ["financial", "qureo", "javascript"]
    assert db.get_entitlement(WEEKLY)["vip_attempts_remaining"] == 0
    assert db.combo_access(WEEKLY)["ok"] is True


def test_failed_qureo_login_skips_javascript_and_charges_only_what_finished(env, monkeypatch):
    calls = _fake_engines(monkeypatch, {"qureo": {"status": "login_failed"}})

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "all", [("ID-1", "bad")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    assert [c[0] for c in calls] == ["financial", "qureo"]          # JavaScript اتخطّت
    assert db.get_entitlement(VIP)["vip_attempts_remaining"] == 9    # الثقافة بس اتخصمت
    report = [t for t in _sent_texts(app) if "الحل الشامل" in t and "منجز" in t][-1]
    assert "الدخول فشل" in report and "اتخطّيت" in report


def test_stop_during_first_platform_prevents_the_rest(env, monkeypatch):
    calls = []

    async def scenario():
        tasks = []
        app = _app(tasks)

        def core_run(username, password, entries, hook, cancel):
            calls.append("financial")
            app.bot_data["combos"][VIP]["abort"] = True             # زي ضغطة «إيقاف» من المستخدم
            cancel.set()
            return {"status": "stopped"}

        monkeypatch.setattr(bot.core, "run_job", core_run)
        monkeypatch.setattr(bot.qureo_engine, "run_job", lambda *a, **k: calls.append("qureo") or {"status": "finished"})
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, VIP, "all", [("ID-1", "p1")])
        await tasks[0]
        return app

    app = asyncio.run(scenario())
    assert calls == ["financial"]
    assert db.get_entitlement(VIP)["vip_attempts_remaining"] == 10
    assert any("اتوقّف" in t for t in _sent_texts(app))


def test_stop_button_between_platforms_aborts_the_chain(env):
    async def scenario():
        app = _app([])
        app.bot_data["combos"][VIP] = {"abort": False}              # حل شامل شغّال بس مفيش منصة شغّالة لحظيًا
        ctx = SimpleNamespace(application=app)
        update, _ = _cb(VIP, "stop")
        await bot.on_stop(update, ctx)
        return app, update

    app, update = asyncio.run(scenario())
    assert app.bot_data["combos"][VIP]["abort"] is True
    assert "الحل الشامل" in update.callback_query.answer.await_args.args[0]


def test_regular_solve_is_blocked_while_a_combo_is_running(env):
    async def scenario():
        app = _app([])
        app.bot_data["combos"][VIP] = {"abort": False}
        ctx = SimpleNamespace(application=app, user_data={})
        update, msg = _cb(VIP, "solve_qureo")
        await bot.on_solve(update, ctx)
        return ctx, msg

    ctx, msg = asyncio.run(scenario())
    assert "حل شامل شغّال" in msg.reply_text.await_args.args[0]
    assert "platform" not in ctx.user_data


def test_second_combo_cannot_start_while_one_is_running(env):
    async def scenario():
        app = _app([])
        app.bot_data["combos"][VIP] = {"abort": False}
        ctx = SimpleNamespace(application=app, user_data={})
        update, msg = _cb(VIP, "combo_fin_py")
        await bot.on_combo_pick(update, ctx)
        return ctx, msg

    ctx, msg = asyncio.run(scenario())
    assert "في حل شغّال" in msg.reply_text.await_args.args[0] and "combo" not in ctx.user_data


def test_subscription_lost_before_launch_refuses_and_wipes_passwords(env, monkeypatch):
    calls = _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        update, _ = _cb(VIP, "combo_fin_py")
        await bot.on_combo_pick(update, ctx)
        creds = ctx.user_data["combo"]["creds"]
        for username, password in (("ID-1", "p1"),):
            u, _m, _c = _txt(VIP, username)
            await bot.on_text(u, ctx)
            with db._lock:                              # الاشتراك خلص قبل ما الباسورد يوصل
                db._conn.execute("UPDATE entitlements SET vip_attempts_remaining=0 WHERE tg_id=?", (VIP,))
                db._conn.commit()
            u, _m, chat = _txt(VIP, password)
            await bot.on_text(u, ctx)
        return tasks, ctx, creds, chat

    tasks, ctx, creds, chat = asyncio.run(scenario())
    assert tasks == [] and calls == []
    assert creds == {} and "combo" not in ctx.user_data           # الباسوردات اتمسحت
    assert "لمشتركي VIP بس" in chat.send_message.await_args.args[0]


def test_saved_username_is_offered_and_reused(env):
    db.save_username(VIP, "SAVED-Q", "javascript")               # كود Qureo اتحفظ قبل كده من منصة تانية

    async def scenario():
        app = _app([])
        ctx = SimpleNamespace(application=app, user_data={})
        update, msg = _cb(VIP, "combo_qureo_both")
        await bot.on_combo_pick(update, ctx)
        offered = msg.reply_html.await_args
        update, msg2 = _cb(VIP, "combo_use_saved")
        await bot.on_combo_use_saved(update, ctx)
        return ctx, offered, msg2

    ctx, offered, msg2 = asyncio.run(scenario())
    assert "SAVED-Q" in offered.args[0]
    assert {"combo_use_saved", "combo_new_user"} <= set(_callbacks(offered.kwargs["reply_markup"]))
    assert ctx.user_data["state"] == "await_combo_pass"
    assert ctx.user_data["combo"]["pending_username"] == "SAVED-Q"
    assert "SAVED-Q" in msg2.reply_html.await_args.args[0]


def test_cancel_wipes_combo_session_and_stale_session_expires(env):
    async def scenario():
        app = _app([])
        ctx = SimpleNamespace(application=app, user_data={})
        update, _ = _cb(VIP, "combo_fin_py")
        await bot.on_combo_pick(update, ctx)
        sess = ctx.user_data["combo"]
        sess["creds"][combo.SHARED_GROUP] = {"username": "F", "password": "secret"}
        update, _ = _cb(VIP, "cancel_flow")
        update.callback_query.message.delete = AsyncMock()
        await bot.on_cancel_flow(update, ctx)
        assert "combo" not in ctx.user_data

        update, _ = _cb(VIP, "combo_fin_py")
        await bot.on_combo_pick(update, ctx)
        ctx.user_data["combo"]["t"] = time.time() - bot.COMBO_SESSION_SECONDS - 5
        u, m, _c = _txt(VIP, "F-CODE")
        await bot.on_text(u, ctx)
        return ctx, m

    ctx, m = asyncio.run(scenario())
    assert "combo" not in ctx.user_data and "الجلسة انتهت" in m.reply_text.await_args.args[0]


def test_owner_can_run_combo_without_any_charge(env, monkeypatch):
    calls = _fake_engines(monkeypatch)

    async def scenario():
        tasks = []
        app = _app(tasks)
        ctx = SimpleNamespace(application=app, user_data={})
        await _drive(app, ctx, OWNER, "fin_js", [("ID-1", "p1")])
        await tasks[0]

    asyncio.run(scenario())
    assert [c[0] for c in calls] == ["financial", "javascript"]
    assert db.get_entitlement(OWNER)["vip_attempts_remaining"] == 0


def test_plans_and_redeem_texts_advertise_the_feature(env):
    assert "الحل الشامل" in bot.subscription_text()
    import subscription_texts as st
    assert "الحل الشامل" in st.redeem_success_text("vip", db.get_entitlement(VIP))
    assert "الحل الشامل" in st.redeem_success_text("vip_unlimited", db.get_entitlement(WEEKLY))
    assert "الحل الشامل" not in st.redeem_success_text("single", db.get_entitlement(SINGLE))
