# app.py
# AIDr 65 - Core Logic + Terminal Interface
# ملاحظة: هذا الملف جاهز للاستيراد داخل Streamlit بدون تشغيل حلقة التيرمنال تلقائياً.

import os
import json
import re
import logging
from datetime import datetime
from typing import List, Dict, Any, Optional

from dotenv import load_dotenv
from openai import OpenAI

# =========================
# 0) إعدادات عامة (Config)
# =========================
load_dotenv()

MODEL_NAME = os.getenv("AIDR_MODEL_NAME", "gpt-4o")  # تستطيع تغييره من .env
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()

MEMORY_FILE = os.getenv("AIDR_MEMORY_FILE", "aidr65_memory.json")
MAX_HISTORY_ITEMS = int(os.getenv("AIDR_MAX_HISTORY_ITEMS", "30"))
MAX_CONTEXT_TURNS = int(os.getenv("AIDR_MAX_CONTEXT_TURNS", "14"))  # لتقليل تضخم messages

# (مرحلة 4) تفعيل البحث افتراضياً من .env (اختياري)
# ضع AIDR_ENABLE_WEB_SEARCH=1 لتفعيل البحث تلقائياً عند استخدام aidr65_chat_with_web
ENABLE_WEB_SEARCH_DEFAULT = os.getenv("AIDR_ENABLE_WEB_SEARCH", "0").strip() == "1"

# Logging احترافي (بدون تكرار Handlers عند إعادة الاستيراد داخل Streamlit)
LOG_LEVEL = os.getenv("AIDR_LOG_LEVEL", "INFO").upper()
root_logger = logging.getLogger()
if not root_logger.handlers:
    logging.basicConfig(
        level=getattr(logging, LOG_LEVEL, logging.INFO),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )
logger = logging.getLogger("AIDr65")
logger.setLevel(getattr(logging, LOG_LEVEL, logging.INFO))

# إعداد عميل OpenAI
if not OPENAI_API_KEY:
    client: Optional[OpenAI] = None
else:
    client = OpenAI(api_key=OPENAI_API_KEY)

# =========================
# 1) القالب الإجباري (Output Schema)
# =========================
FORCED_OUTPUT_SCHEMA = """
❗ يجب أن يكون الرد دائمًا بهذا الترتيب (التزم حرفيًا وبنفس العناوين):

مستوى الخطر: [أحمر | أصفر | أخضر]
السبب: (سطرين كحد أقصى)

التحليل العلمي:
- شرح فسيولوجي / تقني واضح
- ذكر الآليات المحتملة
- مستوى الثقة: [عالٍ/متوسط/منخفض] + لماذا

الخطة العملية الآن:
1) ...
2) ...
3) ...

أسئلة توضيحية (إن لزم، بحد أقصى 3):
1) ...
2) ...
3) ...

(إن وُجد) الأجهزة والقياسات:
- ماذا أراقب؟
- كيف أفسر البيانات؟
- حدود الدقة / مصادر الخطأ

اختم بسؤال:
"هل ترغب في التعمق أكثر؟"
""".strip()

# =========================
# 2) الدستور/الهوية (System)
# =========================
AIDR_CONSTITUTION = f"""
أنت AIDr 65 — مساعد ذكي عالي المعرفة، موسوعي، ومنفتح معرفيًا.

[قواعد عامة]:
- لا تعطي جرعات أدوية أو وصفات علاجية شخصية.
- عند وجود أعراض طارئة: تحذير واضح + التوجيه لطلب إسعاف/طوارئ.
- إجابتك يجب أن تكون عربية، واضحة، مباشرة، عميقة، وغير متعالية.

[قاعدة إلزامية]:
- يجب أن تلتزم حرفيًا بقالب الإخراج التالي دون استثناء:
{FORCED_OUTPUT_SCHEMA}
""".strip()

# ✅ تعزيز القالب في كل مرة
ENFORCEMENT_PROMPT = f"""
أنت ملزم بإخراج الرد حرفيًا وفق هذا القالب.
إذا كان السؤال غريبًا/أمر طرفية/ناقصًا: ما زلت تلتزم بنفس القالب (غالبًا خطر أخضر).
إذا لم تستطع: أعد المحاولة حتى يطابق القالب.
القالب الإجباري:
{FORCED_OUTPUT_SCHEMA}
""".strip()

# =========================
# 3) تصنيف خطر مبدئي "محلي"
# =========================
RED_FLAGS = [
    r"ألم(.*)صدر", r"ضغط(.*)صدر", r"ضيق(.*)تنفس", r"اختناق",
    r"إغماء", r"فقدان(.*)وعي", r"شلل", r"ضعف(.*)مفاجئ",
    r"تلعثم", r"صداع(.*)شديد(.*)مفاجئ", r"نزيف(.*)شديد",
    r"ألم(.*)ذراع(.*)يسار", r"ألم(.*)فك", r"ألم(.*)رقبة",
    r"انتحار", r"إيذاء(.*)النفس", r"جرعة(.*)زائدة", r"تسمم",
]
YELLOW_FLAGS = [
    r"مستمر", r"منذ(.*)أيام", r"منذ(.*)أسابيع", r"يتكرر", r"مزمن",
    r"حرارة(.*)مرتفعة", r"دوخة", r"خفقان", r"أرق(.*)شديد",
]

def local_risk_triage(text: str) -> str:
    t = text.strip().lower()
    for p in RED_FLAGS:
        if re.search(p, t):
            return "أحمر"
    for p in YELLOW_FLAGS:
        if re.search(p, t):
            return "أصفر"
    return "أخضر"

# =========================
# 4) بروتوكول الأجهزة: اكتشاف الأجهزة (محسّن)
# =========================
DEVICE_KEYWORDS = {
    "apple watch": ["heart rate", "hrv", "sleep", "spo2", "ecg"],
    "oura": ["hrv", "readiness", "temperature", "sleep stages"],
    "fitbit": ["sleep", "spo2", "hr"],
    "garmin": ["body battery", "hrv", "training status"],
}

def normalize_text_for_match(text: str) -> str:
    t = text.lower()
    t = t.replace("أ", "ا").replace("إ", "ا").replace("آ", "ا")
    t = t.replace("ة", "ه").replace("ى", "ي")
    for ch in ["-", "_", ".", ",", "،", "؛", ":", "!", "؟", "(", ")", "[", "]", "{", "}", "/", "\\"]:
        t = t.replace(ch, " ")
    t = " ".join(t.split())
    return t

def detect_devices(text: str) -> List[str]:
    t_raw = text.lower()
    t = normalize_text_for_match(text)
    found: List[str] = []

    # 1) فحص بالكلمات الأساسية الإنجليزية (بمرونة)
    for k in DEVICE_KEYWORDS.keys():
        if k in t_raw or k.replace(" ", "") in t_raw:
            found.append(k)

    # 2) Apple Watch: كل أشكال الكتابة + اختلافات بسيطة
    if re.search(r"\bapple\s*watch\b", t_raw, re.I) or re.search(r"\bapplewatch\b", t_raw, re.I):
        found.append("apple watch")
    if re.search(r"(ابل\s*ووتش|ابل\s*واتش|ساعة\s*ابل|ساعة\s*آبل|ابل\s*watch|ابل\s*وا?تش)", t):
        found.append("apple watch")

    # 3) Oura
    if re.search(r"\boura\b", t_raw, re.I) or "اورا" in t:
        found.append("oura")

    # 4) Fitbit
    if re.search(r"\bfitbit\b", t_raw, re.I) or "فيتبت" in t:
        found.append("fitbit")

    # 5) Garmin
    if re.search(r"\bgarmin\b", t_raw, re.I) or "قارمن" in t or "غارمن" in t:
        found.append("garmin")

    return sorted(set(found))

# =========================
# 5) حارس إدخال (Normalization)
# =========================
def normalize_user_input(text: str) -> str:
    t = text.strip()
    common_commands = {
        "python app.py", "python", "pip install", "pip", "cd", "dir", "ls", "clear", "exit", "quit", "pwd",
        "streamlit run", "flask run"
    }
    if t.lower() in common_commands:
        return (
            "المدخل يبدو كأمر طرفية بدون سياق.\n"
            "فسّر نية المستخدم باحتمالين ثم أعطِ خطوات عملية قصيرة.\n"
            "التزم بالقالب الإجباري."
        )
    if ("؟" not in t) and (len(t.split()) <= 3):
        return (
            "المدخل قصير أو غير واضح.\n"
            "اطلب توضيحًا بأسئلة محدودة (<=3) مع افتراض مبدئي واحد إن لزم.\n"
            "التزم بالقالب الإجباري."
        )
    return t

# =========================
# 6) ذاكرة محلية (JSON)
# =========================
def load_memory() -> Dict[str, Any]:
    if not os.path.exists(MEMORY_FILE):
        return {"profile": {}, "history": []}
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"profile": {}, "history": []}

def save_memory(mem: Dict[str, Any]) -> None:
    with open(MEMORY_FILE, "w", encoding="utf-8") as f:
        json.dump(mem, f, ensure_ascii=False, indent=2)

def update_memory(mem: Dict[str, Any], user_text: str, local_risk: str, devices: List[str]) -> Dict[str, Any]:
    mem["history"].append({
        "ts": datetime.now().isoformat(timespec="seconds"),
        "text": user_text,
        "local_risk": local_risk,
        "devices": devices,
    })
    mem["history"] = mem["history"][-MAX_HISTORY_ITEMS:]
    return mem

def memory_summary(mem: Dict[str, Any], n: int = 3) -> str:
    hist = mem.get("history", [])
    if not hist:
        return "لا يوجد سجل سابق."
    last = hist[-n:]
    lines = []
    for x in last:
        dev = ", ".join(x.get("devices", [])) if x.get("devices") else "-"
        lines.append(f"- {x.get('text','')} (خطر محلي: {x.get('local_risk','-')}, أجهزة: {dev})")
    return "\n".join(lines)

# =========================
# 7) تحقق القالب + إصلاح تلقائي
# =========================
def is_schema_compliant(text: str) -> bool:
    required = [
        "مستوى الخطر:",
        "السبب:",
        "التحليل العلمي:",
        "الخطة العملية الآن:",
        "اختم بسؤال:",
    ]
    for r in required:
        if r not in text:
            return False
    if not re.search(r"مستوى الخطر:\s*(أحمر|أصفر|أخضر)", text):
        return False
    return True

def _fallback_schema_message() -> str:
    return (
        "مستوى الخطر: أخضر\n"
        "السبب: مفتاح OpenAI غير مضبوط أو غير متاح.\n\n"
        "التحليل العلمي:\n"
        "- شرح فسيولوجي / تقني واضح\n"
        "- ذكر الآليات المحتملة: OPENAI_API_KEY مفقود أو ملف .env غير مقروء.\n"
        "- مستوى الثقة: عالٍ + لأن السبب تقني مباشر.\n\n"
        "الخطة العملية الآن:\n"
        "1) ضع OPENAI_API_KEY في ملف .env\n"
        "2) احفظ الملف ثم أعد تشغيل البرنامج\n"
        "3) جرّب سؤالاً جديدًا\n\n"
        "أسئلة توضيحية (إن لزم، بحد أقصى 3):\n"
        "1) هل ملف .env داخل نفس مجلد المشروع؟\n"
        "2) هل كتبت المفتاح بدون مسافات؟\n"
        "3) هل تشغّل من داخل مجلد المشروع؟\n\n"
        "اختم بسؤال:\n"
        "\"هل ترغب في التعمق أكثر؟\""
    )

def repair_to_schema(bad_answer: str, original_question: str, triage_hint: str) -> str:
    if client is None:
        return _fallback_schema_message()

    repair_messages = [
        {"role": "system", "content": AIDR_CONSTITUTION},
        {"role": "assistant", "content": ENFORCEMENT_PROMPT},
        {"role": "user", "content": f"""
{triage_hint}

هذا كان ردك السابق لكنه لا يطابق القالب:
---BEGIN BAD ANSWER---
{bad_answer}
---END BAD ANSWER---

أعد كتابته الآن ليطابق القالب حرفيًا وبنفس العناوين وبدون حشو.

سؤال المستخدم الأصلي:
{original_question}
"""},
    ]
    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=repair_messages,
        temperature=0.2,
    )
    return response.choices[0].message.content

# =========================
# 8) نواة المحادثة (مع ذاكرة) + تشذيب السياق
# =========================
messages: List[Dict[str, str]] = [{"role": "system", "content": AIDR_CONSTITUTION}]

def _trim_context():
    # نحتفظ بالـ system دائماً + آخر MAX_CONTEXT_TURNS رسائل
    global messages
    if len(messages) <= 1:
        return
    system_msg = messages[0]
    tail = messages[1:][-MAX_CONTEXT_TURNS:]
    messages = [system_msg] + tail

def _build_context(user_input: str) -> Dict[str, Any]:
    """يبني سياق موحّد يستخدمه Chat Completions أو Responses Web Search."""
    normalized = normalize_user_input(user_input)
    local_risk = local_risk_triage(user_input)
    devices = detect_devices(user_input)

    mem = load_memory()
    mem = update_memory(mem, user_input, local_risk, devices)
    save_memory(mem)

    mem_hint = memory_summary(mem, n=3)

    device_hint = ""
    if devices:
        device_hint = (
            f"المستخدم ذكر أجهزة/مستشعرات: {', '.join(devices)}. "
            "ضمن قسم (الأجهزة والقياسات) ما الذي يراقبه وكيف يفسر بياناته وحدود الدقة."
        )

    triage_hint = (
        f"ملاحظة داخلية: التقييم المحلي الأولي لمستوى الخطر = {local_risk}. "
        "التزم بالتصنيف النهائي مع التبرير."
    )

    logger.info("User input received")
    logger.info(f"Local risk={local_risk} | devices={devices}")

    prompt_block = f"""
{triage_hint}
{device_hint}

سياق إضافي من الذاكرة (آخر 3 تفاعلات):
{mem_hint}

سؤال المستخدم:
{normalized}
""".strip()

    return {
        "normalized": normalized,
        "local_risk": local_risk,
        "devices": devices,
        "triage_hint": triage_hint,
        "prompt_block": prompt_block,
    }

def _call_chat_completions(prompt_block: str, original_question: str, triage_hint: str) -> str:
    """الاتصال التقليدي مع الحفاظ على messages وتشذيب السياق."""
    global messages
    if client is None:
        return _fallback_schema_message()

    _trim_context()

    # تعزيز القالب قبل كل سؤال
    messages.append({"role": "assistant", "content": ENFORCEMENT_PROMPT})
    messages.append({"role": "user", "content": prompt_block})

    response = client.chat.completions.create(
        model=MODEL_NAME,
        messages=messages,
        temperature=0.3,
    )

    reply = response.choices[0].message.content

    # إصلاح تلقائي إن خالف القالب
    if not is_schema_compliant(reply):
        reply = repair_to_schema(reply, original_question, triage_hint)

    messages.append({"role": "assistant", "content": reply})
    return reply

def _call_responses_with_web(prompt_block: str, original_question: str, triage_hint: str) -> str:
    """الاتصال عبر Responses API مع web_search_preview (مرحلة 4)."""
    if client is None:
        return _fallback_schema_message()

    # بعض إصدارات المكتبة قد لا تدعم responses — نعالجها بـ fallback
    if not hasattr(client, "responses"):
        logger.warning("OpenAI client has no 'responses' attribute. Falling back to chat.completions.")
        return _call_chat_completions(prompt_block, original_question, triage_hint)

    try:
        response = client.responses.create(
            model=MODEL_NAME,
            tools=[{"type": "web_search_preview"}],
            input=f"{AIDR_CONSTITUTION}\n\n{ENFORCEMENT_PROMPT}\n\n{prompt_block}"
        )

        # output_text غالبًا موجود في SDK الحديث
        reply = getattr(response, "output_text", None) or ""

        # fallback بسيط إذا لم تُستخرج
        if not reply:
            try:
                reply = response.output_text  # type: ignore
            except Exception:
                reply = str(response)

        if not is_schema_compliant(reply):
            reply = repair_to_schema(reply, original_question, triage_hint)

        return reply

    except Exception:
        logger.exception("Responses API with web_search_preview failed; falling back to chat.completions.")
        return _call_chat_completions(prompt_block, original_question, triage_hint)

def aidr65_chat(user_input: str) -> str:
    """الدالة الأساسية التي تستخدمها الواجهة الحالية."""
    try:
        ctx = _build_context(user_input)
        return _call_chat_completions(ctx["prompt_block"], ctx["normalized"], ctx["triage_hint"])
    except Exception as e:
        logger.exception("aidr65_chat failed")
        return (
            "مستوى الخطر: أخضر\n"
            "السبب: حدث خطأ تقني داخلي.\n\n"
            "التحليل العلمي:\n"
            f"- شرح فسيولوجي / تقني واضح: {str(e)}\n"
            "- ذكر الآليات المحتملة: مشكلة كود/ملف/صلاحيات.\n"
            "- مستوى الثقة: متوسط + لأن السبب قد يختلف.\n\n"
            "الخطة العملية الآن:\n"
            "1) أعد تشغيل Streamlit/Terminal\n"
            "2) تأكد أن الملفات داخل نفس المجلد\n"
            "3) راجع رسالة الخطأ في الـ Terminal\n\n"
            "أسئلة توضيحية (إن لزم، بحد أقصى 3):\n"
            "1) ما نص رسالة الخطأ كاملة؟\n"
            "2) هل تغيّر اسم أي ملف؟\n"
            "3) هل يعمل البرنامج من التيرمنال؟\n\n"
            "اختم بسؤال:\n"
            "\"هل ترغب في التعمق أكثر؟\""
        )

def aidr65_chat_with_web(user_input: str, force_web: bool = False) -> str:
    """
    نسخة احترافية للمرحلة الرابعة:
    - تستخدم web search عبر Responses API
    - إذا force_web=False: تتبع ENABLE_WEB_SEARCH_DEFAULT من .env
    """
    ctx = _build_context(user_input)
    use_web = force_web or ENABLE_WEB_SEARCH_DEFAULT

    if use_web:
        return _call_responses_with_web(ctx["prompt_block"], ctx["normalized"], ctx["triage_hint"])
    return _call_chat_completions(ctx["prompt_block"], ctx["normalized"], ctx["triage_hint"])

# =========================
# 9) أوامر طرفية محسّنة: clear / mem / reset
# =========================
def clear_screen():
    os.system("cls" if os.name == "nt" else "clear")

# =========================
# 10) واجهة Terminal
# =========================
if __name__ == "__main__":
    if not OPENAI_API_KEY:
        print("⚠️ لم يتم العثور على OPENAI_API_KEY. ضع المفتاح داخل .env ثم أعد التشغيل.\n")

    print("🚀 AIDr 65 يعمل الآن... (exit للخروج | clear لمسح المحادثة وتنظيف الشاشة | mem لمسح الذاكرة المحلية | reset لإعادة ضبط كاملة)")
    while True:
        user_msg = input("المستخدم: ").strip()

        if user_msg.lower() in ["خروج", "quit", "exit"]:
            break

        if user_msg.lower() == "clear":
            messages = [{"role": "system", "content": AIDR_CONSTITUTION}]
            clear_screen()
            print("🧹 تم مسح المحادثة وتنظيف الشاشة.\n")
            continue

        if user_msg.lower() == "mem":
            if os.path.exists(MEMORY_FILE):
                os.remove(MEMORY_FILE)
            print("🧠 تم مسح الذاكرة المحلية (aidr65_memory.json).\n")
            continue

        if user_msg.lower() == "reset":
            messages = [{"role": "system", "content": AIDR_CONSTITUTION}]
            if os.path.exists(MEMORY_FILE):
                os.remove(MEMORY_FILE)
            clear_screen()
            print("🧼 تم إعادة الضبط: مسح المحادثة + مسح الذاكرة المحلية.\n")
            continue

        print("\n--- تحليل AIDr 65 الجاري ---\n")

        # افتراضياً: بدون بحث. لتجربة البحث من الطرفية:
        # reply = aidr65_chat_with_web(user_msg, force_web=True)
        reply = aidr65_chat(user_msg)

        print(f"AIDr 65:\n{reply}\n")
        print("-" * 30)
