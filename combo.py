"""
combo.py — «الحل الشامل» لمشتركي VIP: أكتر من منصة لنفس الطالب في مهمة واحدة.

الموديول ده منطق بس (من غير أي اعتماد على تيليجرام) عشان يتختبر لوحده:

  • الباقات المتاحة (كل المنصات / ثقافة + Python / ثقافة + JavaScript / كوريو كامل)
  • مين محتاج كام حساب دخول (Qureo بايثون وجافاسكريبت نفس الحساب → دخول واحد)
  • حساب التكلفة والتأكد إن رصيد الـVIP يكفي قبل البداية
  • تشغيل المنصات ورا بعض (run_chain) مع قواعد التوقف والتخطي
  • نص التقرير النهائي

التنفيذ الفعلي لكل منصة بيتم في bot.run_student_job (نفس المحرك ونفس المسار القديم).
"""
import html
import os

from subscription_texts import LINE, ar_num

# ───────────────────────── المنصات والباقات ─────────────────────────

PLATFORM_LABELS = {
    "financial": "💰 الثقافة المالية",
    "qureo": "🐍 Qureo Python",
    "javascript": "🟨 Qureo JavaScript",
}

# الحل الشامل: كود الدخول والباسورد بيتطلبوا **مرة واحدة** وبيتستخدموا لكل المنصات
# (الثقافة المالية + Qureo Python + Qureo JavaScript بنفس الكود والباسورد).
SHARED_GROUP = "main"
CRED_GROUP = {"financial": SHARED_GROUP, "qureo": SHARED_GROUP, "javascript": SHARED_GROUP}
GROUP_LABELS = {SHARED_GROUP: "🔑 حسابك"}

# فشل الدخول بيتتبّع لكل موقع: Qureo بايثون وجافاسكريبت نفس الموقع (فلو الدخول فشل عليه بنتخطى التاني)،
# لكن فشل الدخول على الثقافة المالية مابيمنعش كوريو (ممكن الحساب موجود على موقع ومش على التاني).
LOGIN_SITE = {"financial": "financial", "qureo": "qureo", "javascript": "qureo"}

COMBOS = {
    "all": {
        "label": "🧩 الكل — ثقافة + Python + JavaScript",
        "platforms": ("financial", "qureo", "javascript"),
    },
    "fin_py": {
        "label": "💰🐍 ثقافة مالية + Python",
        "platforms": ("financial", "qureo"),
    },
    "fin_js": {
        "label": "💰🟨 ثقافة مالية + JavaScript",
        "platforms": ("financial", "javascript"),
    },
    "qureo_both": {
        "label": "🐍🟨 كوريو كامل — Python + JavaScript",
        "platforms": ("qureo", "javascript"),
    },
}

PER_PLATFORM = "per_platform"   # كل منصة بتخلص بتتخصم محاولة (الأسبوع غير المحدود مفيهوش خصم)
PER_COMBO = "per_combo"         # الحل الشامل كله محاولة واحدة


def billing_mode(raw=None):
    """per_platform (الافتراضي) أو per_combo؛ أي قيمة تانية بترجع للافتراضي."""
    value = (raw if raw is not None else os.getenv("COMBO_BILLING", "")).strip().lower()
    return PER_COMBO if value in ("per_combo", "combo", "one") else PER_PLATFORM


def get_combo(key):
    return COMBOS.get(key)


def cred_groups(platforms):
    """مجموعات الدخول المطلوبة بالترتيب من غير تكرار: (financial, qureo)."""
    seen = []
    for platform in platforms:
        group = CRED_GROUP[platform]
        if group not in seen:
            seen.append(group)
    return tuple(seen)


def group_platforms(platforms, group):
    return tuple(p for p in platforms if CRED_GROUP[p] == group)


# ───────────────────────── التكلفة ─────────────────────────

def cost(platforms, billing=PER_PLATFORM):
    return 1 if billing == PER_COMBO else len(platforms)


def affordability(access, platforms, billing=PER_PLATFORM):
    """(ok, needed, have). access = نتيجة db.combo_access (أو kind=owner للمالك).
    غير المحدود والمالك: دايمًا تمام، have = None."""
    needed = cost(platforms, billing)
    if not access or not access.get("ok"):
        return False, needed, 0
    if access.get("kind") in ("unlimited", "owner"):
        return True, needed, None
    have = int(access.get("remaining") or 0)
    return have >= needed, needed, have


def fitting_combos(access, billing=PER_PLATFORM):
    """مفاتيح الباقات اللي رصيد المشترك يكفيها."""
    return [k for k, c in COMBOS.items() if affordability(access, c["platforms"], billing)[0]]


# ───────────────────────── الخطوات ─────────────────────────

def build_steps(platforms, creds):
    """creds = {group: {"username", "password"}} → قايمة خطوات بترتيب المنصات."""
    steps = []
    for platform in platforms:
        group = CRED_GROUP[platform]
        cred = creds[group]
        steps.append({
            "platform": platform,
            "group": group,
            "site": LOGIN_SITE.get(platform, platform),
            "username": cred["username"],
            "password": cred["password"],
        })
    return steps


async def run_chain(steps, run_one, should_abort=lambda: False, allowed=lambda i: None):
    """يشغّل الخطوات ورا بعض ويرجّع نتيجة لكل خطوة (بنفس الترتيب).

    run_one(i, step) -> dict فيه "status" (من bot.run_student_job).
    should_abort() -> True لو المستخدم/الأدمن طلب إيقاف الحل الشامل.
    allowed(i) -> None لو تمام، أو سبب نصي (مثلًا "no_subscription") يتخطى الباقي.

    القواعد:
      • stopped: باقي الخطوات بتتخطّى (المستخدم وقّف).
      • login_failed: باقي خطوات نفس الموقع بتتخطّى (Qureo Python و JavaScript نفس الموقع).
      • أي حالة تانية (stuck / tests_pending / error / timeout): الخطوة الجاية بتكمّل عادي، لأنها منصة مستقلة.
    """
    results = []
    failed_groups = set()
    stopped = False
    for i, step in enumerate(steps):
        base = {"platform": step["platform"], "group": step["group"]}
        if stopped or should_abort():
            stopped = True
            results.append({**base, "status": "skipped", "reason": "stopped"})
            continue
        site = step.get("site") or step["group"]
        if site in failed_groups:
            results.append({**base, "status": "skipped", "reason": "login_failed"})
            continue
        blocked = allowed(i)
        if blocked:
            results.append({**base, "status": "skipped", "reason": blocked})
            continue
        try:
            res = await run_one(i, step)
        except Exception as exc:  # noqa: BLE001 — خطوة واحدة ماتوقّفش الباقي
            res = {"status": "error", "error": type(exc).__name__}
        res = dict(res or {})
        res.setdefault("status", "error")
        results.append({**base, **res})
        if res["status"] == "login_failed":
            failed_groups.add(step.get("site") or step["group"])
        elif res["status"] == "stopped":
            stopped = True
    return results


# ───────────────────────── النصوص ─────────────────────────

STATUS_TEXT = {
    "finished": "✅ اكتملت",
    "already_completed": "ℹ️ كانت منجزة قبل كده",
    "tests_pending": "📝 وقفت عند اختبار",
    "login_failed": "❌ الدخول فشل",
    "stopped": "⛔ اتوقّفت",
    "timeout": "⌛ خلصت المدة القصوى",
    "stuck": "🧩 فيها أنشطة ناقصة",
    "error": "⚠️ حصلت مشكلة",
    "busy": "⏸️ ماقدرتش أبدأها دلوقتي",
    "queue_closed": "⏸️ ماقدرتش أبدأها دلوقتي",
    "queue_full": "⏸️ ماقدرتش أبدأها دلوقتي",
}

SKIP_TEXT = {
    "stopped": "⏭️ اتخطّيت — الحل الشامل اتوقّف",
    "login_failed": "⏭️ اتخطّيت — الدخول فشل على نفس الموقع",
    "no_subscription": "⏭️ اتخطّيت — رصيد اشتراكك مابقاش يكفي",
}

GOOD = ("finished", "already_completed")


def platform_label(platform):
    return PLATFORM_LABELS.get(platform, platform)


def cost_note(billing):
    if billing == PER_COMBO:
        return "🎟️ الحل الشامل كله بيتحسب <b>محاولة واحدة</b> (وبيتخصم لما تخلص فعلًا)."
    return (
        "🎟️ كل منصة بتخلص بتتخصم <b>محاولة واحدة</b> من رصيدك "
        "(الأسبوع غير المحدود مفيهوش خصم)."
    )


def menu_text(access, billing):
    if access.get("kind") in ("unlimited", "owner"):
        balance = "♾️ اشتراكك غير محدود"
    else:
        balance = f"🎟️ رصيدك: <b>{ar_num(access.get('remaining') or 0)}</b> محاولة VIP"
    return (
        "🧩 <b>الحل الشامل</b> — لمشتركي VIP\n"
        f"{LINE}\n"
        "اختار اللي عايز البوت يخلّصه لحسابك <b>مرة واحدة</b>: بتدخل الكود والباسورد <b>مرة واحدة بس</b> "
        "ويتستخدموا لكل المنصات، والبوت بيحلّهم ورا بعض وبيبعتلك تقرير واحد في الآخر.\n\n"
        f"{balance}\n"
        f"{cost_note(billing)}"
    )


def not_vip_text():
    return (
        "🔒 <b>الحل الشامل متاح لمشتركي VIP بس</b>\n"
        f"{LINE}\n"
        "اشترك في باقة الـ١٠ محاولات أو الأسبوع غير المحدود وهتقدر تخلّص أكتر من منصة "
        "لحسابك بضغطة واحدة."
    )


def not_enough_text(needed, have, billing, fits):
    lines = [
        "🚫 <b>رصيدك مش كفاية للباقة دي</b>",
        LINE,
        f"محتاج <b>{ar_num(needed)}</b> من محاولات VIP وعندك <b>{ar_num(have)}</b>.",
    ]
    if fits:
        names = "، ".join(COMBOS[k]["label"] for k in fits)
        lines.append(f"✅ اللي رصيدك يكفيه: {names}")
    else:
        lines.append("جدّد اشتراكك وكمّل 👇")
    return "\n".join(lines)


def intro_text(platforms, billing):
    rows = "\n".join(
        f"{ar_num(i)}. {platform_label(p)}" for i, p in enumerate(platforms, 1)
    )
    return (
        "🧩 <b>بدأ الحل الشامل</b>\n"
        f"{LINE}\n"
        f"{rows}\n\n"
        "هبعتلك رسالة تقدّم لكل منصة، وتقرير واحد في الآخر. "
        "تقدر توقف في أي وقت من زرار «إيقاف الحل».\n"
        f"{cost_note(billing)}"
    )


def step_label(index, total, platform):
    return f"🧩 الحل الشامل — {ar_num(index)} من {ar_num(total)} · {platform_label(platform)}"


def _result_line(index, res, fmt_duration):
    label = platform_label(res.get("platform"))
    status = res.get("status")
    if status == "skipped":
        state = SKIP_TEXT.get(res.get("reason"), "⏭️ اتخطّيت")
        return f"{ar_num(index)}. {label} — {state}"
    state = STATUS_TEXT.get(status, f"❓ {html.escape(str(status))}")
    detail = []
    if status == "finished":
        if res.get("questions"):
            detail.append(f"{ar_num(res['questions'])} سؤال")
        if res.get("activities"):
            detail.append(f"{ar_num(res['activities'])} نشاط")
        if res.get("elapsed"):
            detail.append(fmt_duration(res["elapsed"]))
    tail = f" ({' • '.join(detail)})" if detail else ""
    return f"{ar_num(index)}. {label} — {state}{tail}"


def summary_text(results, fmt_duration, total_elapsed=0):
    good = sum(1 for r in results if r.get("status") in GOOD)
    total = len(results)
    stopped = any(r.get("status") == "stopped" or r.get("reason") == "stopped" for r in results)
    if stopped:
        head = "⛔ <b>الحل الشامل اتوقّف</b>"
    elif good == total:
        head = "🎉 <b>خلص الحل الشامل</b>"
    else:
        head = "🧩 <b>خلص الحل الشامل — وفيه ملاحظات</b>"
    lines = [head, LINE]
    lines += [_result_line(i, r, fmt_duration) for i, r in enumerate(results, 1)]
    lines.append(LINE)
    lines.append(f"✅ منجز: <b>{ar_num(good)}</b> من <b>{ar_num(total)}</b>")
    if total_elapsed:
        lines.append(f"⏱️ الوقت الكلي: <b>{fmt_duration(total_elapsed)}</b>")
    if good != total and not stopped:
        lines.append(
            "\n💡 أي منصة ناقصة تقدر تشغّلها تاني من زرارها العادي وهتكمّل من التقدم المحفوظ."
        )
    return "\n".join(lines)
