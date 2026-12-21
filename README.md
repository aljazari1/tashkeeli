# BookToText
### **Turn Every Book Into Editable Text.**
**تطبيق مكتبي محلي مجاني ومفتوح المصدر لتحويل الكتب والمستندات المصوّرة (PDF) إلى نصوص عربية وإنجليزية قابلة للنسخ والتعديل والبحث — بدون إنترنت وبدون أي API مدفوع.**

---

## نظرة عامة (Overview)

**BookToText** يحوّل ملفات PDF غير القابلة لتحديد النص أو نسخه (مثل الكتب الممسوحة ضوئياً أو الملفات ذات الترميز التالف) إلى مستندات رقمية منظمة، مع الحفاظ على خصوصية كتبك بنسبة 100%:

- **معالجة محلية بالكامل (100% Offline):** لا يتم رفع أي ملف إلى الإنترنت ولا استخدام أي خدمات سحابية أو مفاتيح API مدفوعة.
- **نظام تحليل ذكي قبل OCR:** يفحص كل صفحة أولاً لتحديد ما إذا كانت نصاً رقمياً سليماً، أو صورة تحتاج OCR، أو صفحة مختلطة (نص + مناطق مصورة)، أو صفحة فارغة، أو صفحة بترميز خطوط تالف.
- **دعم أصيل للغة العربية (RTL) والإنجليزية:** يحافظ على ترتيب الكلمات العربية والهمزات والنقاط والتشكيل وعلامات الترقيم وتداخل الكلمات الإنجليزية والأرقام العربية والإنجليزية دون عكس النص.
- **تحسين صور آمن للغة العربية (OpenCV):** تصحيح الميلان، توحيد الخلفيات الصفراء أو غير المتجانسة، وتخفيف الضوضاء بلطف دون طمس نقاط الحروف العربية.
- **ثلاث صيغ تصدير عملية:**
  - **Word (`.docx`):** مع تنسيق RTL أصيل (`<w:bidi/>` و`<w:rtl/>`) وعناوين وفقرات وقوائم وجداول وفواصل صفحات.
  - **TXT (`.txt` UTF-8):** نص نظيف مرتب حسب الصفحات مع فواصل واضحة.
  - **Searchable PDF (`.pdf`):** عبر `OCRmyPDF` لإضافة طبقة نصية غير مرئية قابلة للتحديد والبحث فوق صورة الصفحة الأصلية دون تشويهها.
- **التشكيل الآلي للنصوص العربية (Arabic Automatic Diacritization):** ميزة اختيارية مستقلة تعمل محلياً 100% بعد استخراج النص عبر نموذج **CATT-EO Transformer (ONNX)** مفتوح المصدر بترخيص **Apache 2.0** (مجاني ومسموح تجارياً)، مع الحفاظ على الحروف الأصلية، عدم تشكيل الإنجليزية والأرقام، تخطي الكلمات غير المؤكدة، المقارنة جنباً إلى جنب، التعديل اليدوي للحركات، والتصدير إلى DOCX وTXT وPDF.
- **مناسب للكتب الكبيرة:** معالجة على دفعات (Batching)، حفظ تلقائي للنتائج المرحلية (Checkpointing) للاستئناف، وإمكانية الإيقاف الآمن في أي لحظة.
- **حماية الملف الأصلي واحترام الأمان:** لا يحذف الملف الأصلي أبداً، ولا يحاول تجاوز كلمات المرور؛ بل يطلب كلمة المرور المصرح بها عند وجود حماية.

---

## هيكل المشروع (Project Structure)

```text
BookToText/
├── app.py                     # نقطة تشغيل واجهة Streamlit الرئيسية
├── config.py                  # الإعدادات المركزية واكتشاف Tesseract وtessdata تلقائياً
├── requirements.txt           # مكتبات Python المتوافقة والمستقرة
├── run.bat                    # ملف تشغيل سريع لنظام Windows
├── run.sh                     # ملف تشغيل سريع لنظامي Linux وmacOS
├── README.md                  # دليل التثبيت والتشغيل وحل المشكلات
├── tessdata/                  # مجلد محلي اختياري لملفات لغات Tesseract (ara, eng, osd)
├── modules/
│   ├── models.py              # نماذج البيانات (التحليل، الصفحات، الكتل، التقارير)
│   ├── file_manager.py        # إدارة الملفات المؤقتة ونقاط الحفظ وفحص مساحة القرص
│   ├── pdf_analyzer.py        # المرحلة 1: التحليل الذكي لملفات PDF وكشف الترميز التالف
│   ├── pdf_extractor.py       # المرحلة 2: الاستخراج الرقمي والهجين وترتيب الأعمدة والجداول
│   ├── image_processor.py     # المرحلة 3: تحسين الصور بـ OpenCV بأسلوب آمن للحروف العربية
│   ├── ocr_engine.py          # المرحلة 4: محرك Tesseract OCR وبناء الفقرات ودرجات الثقة
│   ├── arabic_handler.py      # معالجة العربية وRTL والترقيم وتصنيف البنية
│   ├── document_exporter.py   # التصدير إلى Word (DOCX) وTXT (UTF-8)
│   ├── pdf_exporter.py        # إنشاء PDF قابل للبحث (OCRmyPDF + مسار احتياطي + تحقق)
│   └── pipeline.py            # المنسّق الرئيسي (دفعات، توازي آمن، نقاط حفظ، إيقاف آمن)
├── ui/
│   ├── home.py                # واجهة الرفع والتحليل والإعدادات والتقدم المباشر
│   ├── results.py             # واجهة النتائج والمعاينة والبحث والنسخ والتنزيل
│   ├── i18n.py                # ترجمة الواجهة الكاملة (العربية RTL + الإنجليزية LTR)
│   └── styles.css             # تنسيق CSS مخصص وعصري
├── tests/
│   ├── conftest.py            # مولد ملفات اختبار عربية وإنجليزية ومختلطة ومشوهة ومحمية
│   ├── test_pdf_analysis.py   # اختبارات تحليل PDF والاستخراج الرقمي والهجين والحماية
│   ├── test_ocr.py            # اختبارات OpenCV وTesseract والصور الضعيفة والمائلة
│   ├── test_arabic.py         # اختبارات العربية والهمزات والترقيم وترتيب الأعمدة
│   └── test_export.py         # اختبارات DOCX وTXT وSearchable PDF والكتب الكبيرة والواجهة
└── output/                    # مجلد حفظ النتائج النهائية افتراضياً
```

---

## المتطلبات الأساسية (هام جداً)

> **تنبيه مهم:** تثبيت مكتبات Python (`requirements.txt`) **وحده لا يكفي** لتشغيل ميزة OCR وإنشاء PDF القابل للبحث؛ يجب تثبيت **Tesseract OCR** وبيانات اللغتين العربية (`ara`) والإنجليزية (`eng`)، بالإضافة إلى **Ghostscript** لعمل `OCRmyPDF` بكامل كفاءته.

---

## التثبيت والتشغيل على نظام Windows (الأولوية الأولى)

### 1. تثبيت Python (الإصدار 3.11 أو أحدث)
1. نزّل Python من الموقع الرسمي: https://www.python.org/downloads/
2. أثناء التثبيت، **تأكد من تفعيل الخيار**:
   - ✅ **`Add python.exe to PATH`**
3. للتحقق، افتح موجه الأوامر (`Command Prompt`) واكتب:
   ```bat
   python --version
   ```

### 2. تثبيت Tesseract OCR وبيانات اللغتين العربية والإنجليزية
1. نزّل المثبّت الرسمي المجاني لنظام Windows من مشروع UB Mannheim:
   https://github.com/UB-Mannheim/tesseract/wiki
2. أثناء معالج التثبيت:
   - افتح قائمة **`Additional language data (download)`** وحدد:
     - ✅ **Arabic (`ara`)**
     - ✅ **English (`eng`)** (مثبتة افتراضياً)
   - يُنصح بالإبقاء على مسار التثبيت الافتراضي:
     `C:\Program Files\Tesseract-OCR`
3. أضف المسار `C:\Program Files\Tesseract-OCR` إلى متغير البيئة `PATH` (ملاحظة: ملف `run.bat` يكتشف هذا المسار تلقائياً حتى لو نسيت إضافته إلى `PATH`).
4. **إذا أردت إضافة ملف اللغة العربية يدوياً (أو استخدام نموذج أدق `tessdata_best`):**
   - نزّل الملف المجاني `ara.traineddata` من:
     https://github.com/tesseract-ocr/tessdata_best/raw/main/ara.traineddata
   - ضعه داخل مجلد `BookToText\tessdata\` أو داخل `C:\Program Files\Tesseract-OCR\tessdata\`.
5. للتحقق من نجاح التثبيت:
   ```bat
   tesseract --version
   tesseract --list-langs
   ```
   يجب أن تظهر `ara` و`eng` في القائمة.

### 3. تثبيت المتطلبات الإضافية لـ OCRmyPDF (Ghostscript)
- نزّل وثبّت **Ghostscript** (الإصدار 64-bit المجاني AGPL) من:
  https://www.ghostscript.com/releases/gsdnld.html
- يساعد Ghostscript مكتبة `OCRmyPDF` في معالجة ملفات PDF المعقدة وإنتاج نسخ قابلة للبحث بجودة عالية.

### 4. نموذج التشكيل الآلي للنصوص العربية (Arabic Automatic Diacritization)
يستخدم BookToText نموذج **CATT-EO (Character-based Arabic Tashkeel Transformer)** بترميز ONNX عبر `onnxruntime` (ترخيص **Apache 2.0**، مجاني ومسموح للاستخدام التجاري، يعمل على CPU محلياً دون PyTorch ودون إنترنت):
- النموذج محفوظ بالفعل في: `models/tashkeel/catt_eo.int8.onnx` (~21.6 MB).
- في حال تنزيله يدوياً على جهاز جديد (لمرة واحدة فقط أثناء الإعداد):
  ```bash
  curl -fL -o models/tashkeel/catt_eo.int8.onnx https://huggingface.co/TigreGotico/catt-diacritizer/resolve/main/catt_eo.int8.onnx
  ```

### 5. تشغيل البرنامج على Windows (بضغطة واحدة)
1. افتح مجلد `BookToText`.
2. انقر نقراً مزدوجاً على الملف **`run.bat`**.
3. سيقوم `run.bat` تلقائياً بإنشاء بيئة افتراضية (`.venv`) وتثبيت `requirements.txt` في المرة الأولى فقط، ثم فتح واجهة **BookToText** مباشرة في متصفحك على العنوان المحلي (`http://localhost:8501`).
4. بعد اكتمال التثبيت الأول، يعمل التطبيق **بدون اتصال بالإنترنت نهائياً**.

*(للتشغيل اليدوي عبر سطر الأوامر على Windows)*:
```bat
cd BookToText
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
streamlit run app.py
```

---

## التثبيت والتشغيل على نظام Linux

### 1. تثبيت المتطلبات الخارجية (Tesseract + العربية + الإنجليزية + Ghostscript)

**على Ubuntu / Debian:**
```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-ara tesseract-ocr-eng ghostscript
```

**على Arch Linux / Manjaro:**
```bash
sudo pacman -S --needed python tesseract tesseract-data-ara tesseract-data-eng ghostscript
```

**على Fedora:**
```bash
sudo dnf install -y python3 tesseract tesseract-langpack-ara tesseract-langpack-eng ghostscript
```

*(بديل بدون صلاحيات root لملف اللغة العربية)*: ضع `ara.traineddata` و`eng.traineddata` و`osd.traineddata` و`pdf.ttf` داخل المجلد المحلي `BookToText/tessdata/` وسيتعرف عليها البرنامج تلقائياً.

### 2. التشغيل على Linux
```bash
cd BookToText
chmod +x run.sh
./run.sh
```
أو يدوياً:
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

---

## التثبيت والتشغيل على نظام macOS

### 1. تثبيت المتطلبات عبر Homebrew
```bash
brew install python tesseract tesseract-lang ghostscript
```
*(توفر حزمة `tesseract-lang` ملفات اللغة العربية `ara` وجميع اللغات المدعومة).*

### 2. التشغيل على macOS
```bash
cd BookToText
chmod +x run.sh
./run.sh
```

---

## تشغيل الاختبارات (Quality Assurance)

لتشغيل كامل حزمة الاختبارات الحقيقية (التحليل، OCR عربي/إنجليزي/مختلط، الصفحات المائلة والضعيفة، التصدير إلى Word/TXT/Searchable PDF، الحماية، الكتب الكبيرة، وفحص الواجهة):

```bash
# Linux / macOS
.venv/bin/pytest -v -s tests/

# Windows
.venv\Scripts\pytest -v -s tests\
```

---

## حلول المشكلات الشائعة (Troubleshooting)

| المشكلة | السبب المحتمل | الحل |
| :--- | :--- | :--- |
| **لم يتم العثور على Tesseract OCR** | البرنامج غير مثبت أو غير مضاف إلى `PATH`. | ثبّت Tesseract OCR، وتأكد من وجود `tesseract.exe` في `C:\Program Files\Tesseract-OCR` أو أضفه إلى `PATH` ثم أعد تشغيل النافذة. |
| **ملف اللغة العربية `ara.traineddata` غير متوفر** | لم يتم تحديد اللغة العربية عند تثبيت Tesseract. | نزّل `ara.traineddata` من مستودع `tesseract-ocr/tessdata_best` وضعه في `BookToText/tessdata/` أو في مجلد `tessdata` الخاص بـ Tesseract. |
| **الملف محمي بكلمة مرور** | ملف PDF مشفّر ويتطلب تصريح فتح. | أدخل كلمة المرور المصرح بها في الحقل الذي يظهر تلقائياً بالواجهة. التطبيق لا يتجاوز الحماية. |
| **دقة OCR منخفضة في بعض الصفحات** | المسح الضوئي قديم أو باهت أو منخفض الدقة. | اختر جودة **"عالية الدقة"** مع تفعيل خيار تحسين الصور ("تلقائي ذكي" أو "تفعيل التحسين لجميع الصفحات") وتصحيح الميلان. |
| **الكتاب كبير جداً (مئات الصفحات)** | استهلاك عالٍ للوقت أو الذاكرة. | استخدم جودة **"سريعة"** أو **"متوازنة"**، أو قسّم المعالجة باستخدام خيار **"نطاق الصفحات"**، مع إبقاء خيار **"الاستئناف من نقطة الحفظ"** مفعّلاً. |
| **تراكم الملفات المؤقتة** | إيقاف عملية سابقة أو معالجة عدة كتب كبيرة. | اضغط زر **"تنظيف الملفات المؤقتة"** من الشريط الجانبي (لا يحذف نتائجك النهائية). |

---

## الخصوصية والترخيص

- جميع المكونات المستخدمة مجانية ومفتوحة المصدر (`PyMuPDF`, `Tesseract OCR`, `pytesseract`, `OCRmyPDF`, `OpenCV`, `Pillow`, `python-docx`, `pypdf`, `Streamlit`).
- تتم كل العمليات محلياً على جهازك فقط؛ لا يتم إرسال أي نص أو صفحة أو ملف إلى أي خادم خارجي.
