import os
import json
import re
from datetime import datetime
import streamlit as st

from app import aidr65_chat, aidr65_chat_with_web

MEMORY_FILE = os.getenv("AIDR_MEMORY_FILE", "aidr65_memory.json")

# =========================
# إعدادات الصفحة
# =========================
st.set_page_config(page_title="AIDr 65", page_icon="🧬", layout="centered")

# RTL + تنسيق محسّن (احترافي)
st.markdown("""
<style>
.stApp { direction: rtl; text-align: right; }
.stChatMessage { text-align: right; }
.stChatInput { direction: rtl; }
section[data-testid="stSidebar"] { direction: rtl; text-align: right; }
small { direction: rtl; }
hr { margin: 0.75rem 0; }
</style>
""", unsafe_allow_html=True)

st.title("🧬 AIDr 65")
st.caption("واجهة ويب — تستدعي العقل من app.py (ذاكرة محلية + بحث اختياري عبر الإنترنت)")

# =========================
# أدوات مساعدة: عرض/تنظيف/تقسيم
# =========================
def extract_risk_level(text: str) -> str:
    m = re.search(r"مستوى الخطر:\s*(أحمر|أصفر|أخضر)", text)
    return m.group(1) if m else ""

def show_risk_banner(level: str):
    if level == "أحمر":
        st.error("🚨 مستوى الخطر: أحمر (تنبيه عالي)")
    elif level == "أصفر":
        st.warning("⚠️ مستوى الخطر: أصفر (تنبيه متوسط)")
    elif level == "أخضر":
        st.success("✅ مستوى الخطر: أخضر (مطمئن)")

def clean_optional_sections(reply: str) -> str:
    """
    تحسين عرض الرد:
    - إذا كانت الأجهزة/القياسات غير مفيدة (كلها 'غير متوفر') يتم إخفاؤها.
    - إذا كان قسم الأسئلة التوضيحية فارغ/ضعيف جداً يتم إخفاؤه.
    """
    text = (reply or "").strip()

    # إخفاء قسم الأجهزة إذا كله "غير متوفر"
    def _drop_devices_if_unhelpful(m):
        block = m.group(0)
        if "غير متوفر" in block:
            return ""
        return block

    text = re.sub(
        r"\(إن وُجد\)\s*الأجهزة والقياسات:\s*(?:-.*\n?)+(?=\nاختم بسؤال:)",
        _drop_devices_if_unhelpful,
        text,
        flags=re.MULTILINE
    )

    # حذف قسم الأسئلة إذا كان عبارة عن نقاط فارغة/غير متوفر
    text = re.sub(
        r"أسئلة توضيحية\s*\(إن لزم، بحد أقصى 3\):\s*(?:\s*\d\)\s*(?:\.\.\.|غير متوفر)?\s*\n?)+",
        "",
        text,
        flags=re.MULTILINE
    )

    return text.strip()

def split_sections(reply: str) -> dict:
    """تقسيم الرد إلى أقسام قابلة للطي بناءً على عناوين القالب."""
    reply = (reply or "").strip()
    sections = {
        "مستوى الخطر + السبب": "",
        "التحليل العلمي": "",
        "الخطة العملية الآن": "",
        "أسئلة توضيحية": "",
        "الأجهزة والقياسات": "",
        "الختام": "",
    }

    m = re.search(r"(مستوى الخطر:.*?\nالسبب:.*?)(?=\n\nالتحليل العلمي:)", reply, re.S)
    if m:
        sections["مستوى الخطر + السبب"] = m.group(1).strip()

    m = re.search(r"(التحليل العلمي:.*?)(?=\n\nالخطة العملية الآن:)", reply, re.S)
    if m:
        sections["التحليل العلمي"] = m.group(1).strip()

    m = re.search(r"(الخطة العملية الآن:.*?)(?=\n\nأسئلة توضيحية|\n\n\(إن وُجد\)|\n\nاختم بسؤال:)", reply, re.S)
    if m:
        sections["الخطة العملية الآن"] = m.group(1).strip()

    m = re.search(r"(أسئلة توضيحية.*?)(?=\n\n\(إن وُجد\)|\n\nاختم بسؤال:)", reply, re.S)
    if m:
        sections["أسئلة توضيحية"] = m.group(1).strip()

    m = re.search(r"(\(إن وُجد\)\s*الأجهزة والقياسات:.*?)(?=\n\nاختم بسؤال:)", reply, re.S)
    if m:
        sections["الأجهزة والقياسات"] = m.group(1).strip()

    m = re.search(r"(اختم بسؤال:.*)$", reply, re.S)
    if m:
        sections["الختام"] = m.group(1).strip()

    # fallback بسيط إذا لم ينقسم الرد (لأي سبب)
    if not any(sections.values()):
        sections["مستوى الخطر + السبب"] = reply

    return sections

def load_memory_preview(n: int = 5):
    if not os.path.exists(MEMORY_FILE):
        return []
    try:
        with open(MEMORY_FILE, "r", encoding="utf-8") as f:
            mem = json.load(f)
        hist = mem.get("history", [])
        return hist[-n:]
    except Exception:
        return []

def clear_local_memory_file():
    if os.path.exists(MEMORY_FILE):
        os.remove(MEMORY_FILE)

# =========================
# كاش للردود (احترافي)
# =========================
@st.cache_data(ttl=300, show_spinner=False)  # 5 دقائق
def cached_reply(prompt: str, use_web: bool, mode: str) -> str:
    """
    كاش لتحسين الأداء عند تكرار نفس السؤال بسرعة.
    ملاحظة: app.py لديه ذاكرة محلية (JSON) ستستمر بالتحديث.
    """
    mode_hint = (
        "اكتب بأسلوب مبسط لعامة المستخدمين، وقلّل المصطلحات التقنية قدر الإمكان."
        if mode == "عرض عام"
        else "اكتب بأسلوب طبي/تقني أكثر، مع مصطلحات علمية عند الحاجة وبشكل منظم."
    )
    final_prompt = f"{mode_hint}\n\nسؤال المستخدم: {prompt}"

    if use_web:
        return aidr65_chat_with_web(final_prompt, force_web=True)
    return aidr65_chat(final_prompt)

# =========================
# Session State
# =========================
if "chat" not in st.session_state:
    st.session_state.chat = []

if "use_web" not in st.session_state:
    st.session_state.use_web = False  # افتراضيًا بدون بحث

if "mode" not in st.session_state:
    st.session_state.mode = "عرض عام"

# =========================
# الشريط الجانبي (احترافي + UX)
# =========================
with st.sidebar:
    st.subheader("⚙️ الإعدادات")

    st.session_state.mode = st.radio(
        "🧾 نمط العرض",
        ["عرض عام", "عرض طبي"],
        index=0 if st.session_state.mode == "عرض عام" else 1,
        help="عرض عام: مبسط. عرض طبي: تقني ومنهجي."
    )

    st.session_state.use_web = st.toggle(
        "🔎 تفعيل البحث عبر الإنترنت",
        value=st.session_state.use_web,
        help="عند التفعيل سيستخدم AIDr 65 أداة web_search_preview (قد تكون أبطأ لكنها أحدث)."
    )

    if st.session_state.use_web:
        st.info("🔎 البحث عبر الإنترنت: مفعّل")
    else:
        st.caption("🔎 البحث عبر الإنترنت: غير مفعّل")

    st.divider()
    st.subheader("🧰 أدوات")

    c1, c2 = st.columns(2)
    with c1:
        if st.button("🧹 مسح الواجهة"):
            st.session_state.chat = []
            st.rerun()

    with c2:
        if st.button("🧠 مسح JSON"):
            clear_local_memory_file()
            st.success("تم مسح الذاكرة المحلية (aidr65_memory.json).")
            st.rerun()

    if st.button("🧼 Reset كامل (واجهة + ذاكرة)"):
        st.session_state.chat = []
        clear_local_memory_file()
        st.success("تمت إعادة الضبط بالكامل.")
        st.rerun()

    st.divider()
    st.subheader("🎯 أمثلة جاهزة (Demo)")
    st.caption("تساعدك في اختبار النظام بسرعة.")
    if st.button("مثال: HRV والنوم (Apple Watch)"):
        st.session_state.chat.append({"role": "user", "content": "عندي Apple Watch وHRV منخفض أثناء النوم، ماذا يعني؟"})
        st.rerun()

    if st.button("مثال: أرق شديد + قلق"):
        st.session_state.chat.append({"role": "user", "content": "أعاني من أرق شديد منذ أسبوعين مع قلق، ما السبب وما الخطة؟"})
        st.rerun()

    st.divider()
    st.subheader("🧠 ملخص الذاكرة المحلية (آخر 5)")
    preview = load_memory_preview(n=5)
    if not preview:
        st.caption("لا يوجد سجل بعد.")
    else:
        for item in reversed(preview):
            devices = item.get("devices", [])
            dev_txt = ", ".join(devices) if devices else "-"
            st.write(f"• {item.get('text','')}  | خطر: {item.get('local_risk','-')} | أجهزة: {dev_txt}")

    st.divider()
    st.caption(f"🕒 آخر تحديث: {datetime.now().strftime('%Y-%m-%d %H:%M')}")

# =========================
# عرض المحادثة
# =========================
for m in st.session_state.chat:
    with st.chat_message(m["role"]):
        st.markdown(m["content"])

# =========================
# إدخال المستخدم
# =========================
prompt = st.chat_input("اكتب سؤالك هنا...")
if prompt:
    st.session_state.chat.append({"role": "user", "content": prompt})
    with st.chat_message("user"):
        st.markdown(prompt)

    with st.chat_message("assistant"):
        with st.spinner("AIDr 65 يفكّر..."):
            reply = cached_reply(prompt, st.session_state.use_web, st.session_state.mode)

        # بانر مستوى الخطر
        level = extract_risk_level(reply)
        show_risk_banner(level)

        # تنظيف وتحسين العرض
        reply_to_show = clean_optional_sections(reply)
        parts = split_sections(reply_to_show)

        # حالة البحث بشكل أنيق
        if st.session_state.use_web:
            st.caption("🔎 تم استخدام البحث عبر الإنترنت لهذا الرد.")
        else:
            st.caption("🧠 رد بدون بحث عبر الإنترنت (اعتمادًا على المعرفة العامة + سياقك).")

        # عرض أقسام قابلة للطي
        if parts["مستوى الخطر + السبب"]:
            st.markdown(parts["مستوى الخطر + السبب"])

        with st.expander("🔬 التحليل العلمي", expanded=True):
            st.markdown(parts["التحليل العلمي"] or "غير متوفر")

        with st.expander("🧭 الخطة العملية الآن", expanded=True):
            st.markdown(parts["الخطة العملية الآن"] or "غير متوفر")

        if parts["أسئلة توضيحية"]:
            with st.expander("❓ أسئلة توضيحية", expanded=False):
                st.markdown(parts["أسئلة توضيحية"])

        if parts["الأجهزة والقياسات"]:
            with st.expander("⌚ الأجهزة والقياسات", expanded=False):
                st.markdown(parts["الأجهزة والقياسات"])

        if parts["الختام"]:
            st.markdown(parts["الختام"])

    # نخزن النسخة المعروضة (المنظفة) لتبدو المحادثة احترافية دائماً
    st.session_state.chat.append({"role": "assistant", "content": reply_to_show})
