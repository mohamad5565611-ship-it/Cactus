#!/usr/bin/env python3
import os
import uuid
import base64
import io
from flask import Flask, request, render_template_string
from werkzeug.utils import secure_filename
from PIL import Image

# try load .env if present (optional)
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# use classic openai client style to avoid the proxies error
import openai
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")
if not OPENAI_API_KEY:
    raise RuntimeError("Please set OPENAI_API_KEY environment variable before running the app.")
openai.api_key = OPENAI_API_KEY

# Config
UPLOAD_FOLDER = "uploads"
ALLOWED_EXT = {"png", "jpg", "jpeg", "gif", "bmp"}
MAX_MB = 3
MAX_PIX = 800
PORT = int(os.getenv("PORT", 8000))

app = Flask(__name__)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
if not os.path.exists(UPLOAD_FOLDER):
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)

# HTML template
INDEX_HTML = """
<!doctype html>
<html lang="ar">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>روبوت تحليل الصور بالذكاء الاصطناعي</title>
  <style>
    body{font-family:Tahoma,Arial;direction:rtl;background:#121212;padding:18px;color:#e0e0e0}
    .card{max-width:820px;margin:14px auto;background:#1e1e1e;padding:24px;border-radius:12px;box-shadow:0 8px 30px rgba(0,0,0,0.2);border:1px solid #333}
    h2{color:#00d4d4;text-shadow:0 0 5px rgba(0,212,212,0.4)}
    p{color:#b0b0b0}
    input,textarea,button{font-size:15px;border-radius:8px;padding:12px;border:1px solid #444;background:#2a2a2a;color:#e0e0e0;width:100%;box-sizing:border-box}
    input::placeholder,textarea::placeholder{color:#777}
    input[type=file]{display:block;margin-bottom:12px;padding:10px;background:#222}
    textarea{height:70px;margin-top:8px}
    button{background:#00d4d4;color:#121212;font-weight:bold;padding:12px 18px;border:none;cursor:pointer;margin-top:12px;transition:background 0.2s}
    button:hover{background:#2effff}
    #result{margin-top:18px;white-space:pre-wrap;background:#252525;padding:16px;border-radius:8px;border:1px solid #444;min-height:120px;color:#f0f0f0;font-size:16px;line-height:1.7}
    .form-group{margin-bottom:10px}
    .form-group input, .form-group textarea{width:100%}
    .note{margin-top:15px;color:#888;font-size:13px}
  </style>
</head>
<body>
  <div class="card">
    <h2>أرسل صورتك للتحليل الفوري</h2>
    <p>اكتب توجيهًا لتحليل معين، أو اتركه فارغًا للتحليل القياسي للشخصيات.</p>

    <form method="post" enctype="multipart/form-data" action="/upload">
      <div class="form-group">
        <input type="file" name="file" accept="image/*" required>
      </div>
      <div class="form-group">
        <input type="text" name="name" placeholder="اسمك (اختياري)">
      </div>
      <div class="form-group">
        <input type="text" name="life_sentence" placeholder="صف حياتك بجملة (اختياري)">
      </div>
      <div class="form-group">
        <textarea name="style" placeholder="اكتب توجيهًا هنا (مثال: وصف نفسي، قوة وضعف...)"></textarea>
      </div>
      <button type="submit">🚀 حلّل الآن</button>
    </form>

    <div id="result">{{ initial or "" }}</div>
    <p class="note">ملاحظة: التحليلات نفسية تخمينية مبنية على تعابير الوجه ولغة الجسد فقط — ليست تشخيصًا طبياً.</p>
  </div>
</body>
</html>
"""

# Helpers
def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXT

def size_mb(file_storage) -> float:
    file_storage.stream.seek(0, os.SEEK_END)
    size = file_storage.stream.tell()
    file_storage.stream.seek(0)
    return size / (1024 * 1024)

# Build prompt focused on people/personality
def build_prompt(user_name: str, user_style: str, life_sentence: str) -> str:
    user_part = f"المستخدم: {user_name}.\n" if user_name else ""
    life_part = f"يصف حياته بجملة: {life_sentence}\n" if life_sentence else ""
    prompt = (
        f"{user_part}{life_part}التوجيه: {user_style}\n\n"
        "المطلوب (أجب بالعربية الفصحى، وبأسلوب متأمل ومُنظّم، بناءً على الصورة المرفقة):\n"
        "1) ابدأ بقسم 'تفكير عميق' يصف المزاج العام للمشهد.\n"
        "2) إذا توجد أشخاص في الصورة: لكل شخص اكتفِ بما يلي (أ) وصف مظهري مختصر (ملابس، وضعية) (ب) احتمالات الحالة النفسية أو المزاج الظاهر (مثلاً: متوتر، حزين، واثق) (ج) نقاط قوة وضعف ظاهرة بناءً على لغة الجسد والتعابير.\n"
        "3) أضف تفسيرًا خياليًا قصيرًا يربط العواطف بالقصة المحتملة لكل شخص.\n"
        "4) اختم بنصيحة ودية ومُختصرة لكل شخص.\n\n"
        "تنبيه أخلاقي: كل استنتاجاتك تخمينية. لا تقدم تشخيصات طبية أو نفسية حقيقية، واذكر أنها احتمالات إن طُلب منك.\n"
        "ابدأ الآن بالتحليل."
    )
    return prompt

# Routes
@app.route("/", methods=["GET"])
def index():
    return render_template_string(INDEX_HTML, initial="", max_mb=MAX_MB)

@app.route("/upload", methods=["POST"])
def upload():
    if "file" not in request.files:
        return render_template_string(INDEX_HTML, initial="❌ لم يتم إرسال ملف.", max_mb=MAX_MB)
    f = request.files["file"]
    if f.filename == "":
        return render_template_string(INDEX_HTML, initial="❌ لم يتم اختيار ملف.", max_mb=MAX_MB)
    if not allowed_file(f.filename):
        return render_template_string(INDEX_HTML, initial="❌ نوع الملف غير مدعوم.", max_mb=MAX_MB)

    mb = size_mb(f)
    if mb > MAX_MB:
        return render_template_string(INDEX_HTML, initial=f"❌ حجم الملف ({mb:.2f}MB) أكبر من الحد ({MAX_MB}MB). صغّر الصورة ثم حاول.", max_mb=MAX_MB)

    # read and resize
    try:
        img = Image.open(f.stream).convert("RGB")
    except Exception as e:
        return render_template_string(INDEX_HTML, initial="❌ خطأ بقراءة الصورة: " + str(e), max_mb=MAX_MB)

    img.thumbnail((MAX_PIX, MAX_PIX))

    # convert image to base64
    buffered = io.BytesIO()
    img.save(buffered, format="JPEG", quality=75)
    img_b64 = base64.b64encode(buffered.getvalue()).decode("utf-8")

    user_style = (request.form.get("style") or "تحليل قياسي للشخصيات").strip()
    user_name = (request.form.get("name") or "").strip()
    life_sentence = (request.form.get("life_sentence") or "").strip()

    prompt_text = build_prompt(user_name, user_style, life_sentence)

    # Call OpenAI with image
    try:
        resp = openai.ChatCompletion.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": "أنت مساعد يكتب بالعربية الفصحى ويتأمل في مشاعر الأشخاص من الصور."},
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt_text},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:image/jpeg;base64,{img_b64}"}
                        }
                    ]
                }
            ],
            max_tokens=700,
            temperature=0.85,
        )
        # extract reply
        reply = ""
        if "choices" in resp and len(resp["choices"]) > 0:
            ch = resp["choices"][0]
            if isinstance(ch.get("message"), dict):
                reply = ch["message"].get("content", "")
            else:
                reply = ch.get("text", "")
        else:
            reply = str(resp)
    except Exception as e:
        return render_template_string(INDEX_HTML, initial="خطأ من OpenAI: " + str(e), max_mb=MAX_MB)

    # show reply
    return render_template_string(INDEX_HTML, initial=reply, max_mb=MAX_MB)

if __name__ == "__main__":
    print(f"Starting server on 0.0.0.0:{PORT} — open http://127.0.0.1:{PORT}")
    app.run(host="0.0.0.0", port=PORT, debug=False)
