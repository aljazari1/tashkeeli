<div align="center">
  <img src="./docs/assets/dino_mascot.png" alt="شعار تشكيلي" width="128" />
  <h1>تشكيلي (Tashkeeli)</h1>
  <p><strong>شَكِّلْ كُتُبَكَ وَنُصُوصَكَ الْعَرَبِيَّةَ بِالْحَرَكَاتِ الصَّحِيحَةِ بِسُهُولَةٍ وَسُرْعَةٍ</strong></p>
  <p>
    <a href="https://aljazari1.github.io/altashkeel/"><strong>🚀 افتح موقع تشكيلي مباشرةً عبر المتصفح (بدون تثبيت)</strong></a>
  </p>
</div>

---

## نظرة عامة

**تشكيلي** مشروع عربي مجاني ومفتوح المصدر لتشكيل النصوص والكتب العربية (بصيغة PDF النصية والمصوّرة) بالحركات الكاملة، مع إمكانية المراجعة والمقارنة والتعديل اليدوي والتصدير إلى **Word (DOCX)** و**TXT** و**PDF مُشَكَّل**.

يعمل المشروع بطريقتين متكاملتين دون إرسال ملفاتك إلى أي خادم خارجي:
1. **نسخة الويب المباشرة (موصى بها):** تعمل فورًا داخل المتصفح عبر الرابط [aljazari1.github.io/altashkeel](https://aljazari1.github.io/altashkeel/) على جميع الأنظمة (Windows وLinux وmacOS وAndroid وiOS) دون أي تثبيت.
2. **تطبيق سطح المكتب المحلي (اختياري):** نسخة Python / Streamlit لمن يريد معالجة الكتب الضخمة جدًّا (مئات الصفحات) مع حفظ تلقائي للنتائج المرحلية واستئناف المعالجة.

---

## صور من التطبيق

### 1. الواجهة الرئيسية ورفع كتب PDF
![الواجهة الرئيسية لموقع تشكيلي](./assets/screenshots/home_pdf.png)

### 2. التشكيل المباشر للنصوص العربية والمقارنة والتعديل اليدوي للحركات
![التشكيل المباشر والمقارنة اليدوية في تشكيلي](./assets/screenshots/tashkeel_studio.png)

### 3. نتائج قراءة وتشكيل كتاب PDF مصوّر
![نتائج تشكيل كتاب PDF في تشكيلي](./assets/screenshots/pdf_results.png)

---

## المزايا الرئيسية

- **تشكيل عربي دقيق مدعوم بالمعجم والقواعد اللغوية:** يجمع بين نموذج التشكيل السياقي **CATT-EO (ONNX)** ومعجم عربي واسع موثّق (أكثر من 35,000 كلمة عربية وقرابة 9,660 جذعًا وثوابت لغوية) مع قواعد صرفية وصوتية صارمة (أحكام اللام الشمسية والقمرية مع استثناء أفعال ومصادر «افتعل» مثل «الْتَقَى» و«الْتَزَمَ»، وضبط لفظ الجلالة «اللَّه»، وانسجام حركة الضمير، ومنع تكرار التنوين وتنوين المعرّف بأل، مع الحفاظ التام على الحروف الأصلية دون أي تعديل).
- **تحسين دقة قراءة الكتب المصوّرة:** معالجة ذكية لصفحات PDF المصوّرة مع تحقق معجمي عربي يصحّح الأخطاء الشائعة في النقاط والفواصل والمسافات دون المساس بالكلمات العربية الصحيحة.
- **سرعة عالية دون التنازل عن الدقة:** معالجة متوازية لصفحات الكتب المصوّرة، وتشغيل التشكيل في خيط خلفي (Web Worker) بالتوازي مع القراءة، مع تخزين مؤقت في ذاكرة المتصفح (Cache API) وتسريع فوري للجمل المتكررة.
- **تصدير عملي متعدد الصيغ:**
  - **مستند Word مُشَكَّل (`.docx`)** بتنسيق عربي أصيل من اليمين إلى اليسار (`RTL`).
  - **ملف نصي مُشَكَّل (`.txt` UTF-8)** منسّق حسب الصفحات.
  - **ملف PDF مُشَكَّل** بخط عربي واضح وقابل للتحديد والنسخ (مع خيار إضافي لإنشاء PDF قابل للبحث).
- **معاينة ومقارنة وتعديل يدوي:** مقارنة جنبًا إلى جنب بين النص الأصلي والنص المُشَكَّل، وشريط سريع لإدراج الحركات يدويًّا قبل التنزيل.
- **خصوصية كاملة:** تتم جميع العمليات محليًّا على جهازك أو داخل متصفحك فقط، ولا تُرفع كتبك إلى أي خادم.

---

## طريقة الاستخدام

### أولًا: عبر المتصفح مباشرةً (بدون تثبيت — لجميع الأنظمة)

افتح الرابط التالي من أي متصفح حديث (Chrome أو Edge أو Firefox أو Safari):

**https://aljazari1.github.io/altashkeel/**

- ارفع ملف PDF عربي واضغط **«ابدأ الآن»**، أو انتقل إلى تبويب **«تشكيل نص مباشر»** للصق أي نص وتشكيله فورًا.
- في الزيارة الأولى تُحفَظ ملفات التشكيل والمعجم محليًّا داخل ذاكرة المتصفح لتصبح الاستخدامات التالية سريعة جدًّا.

---

### ثانيًا: التثبيت والتشغيل المحلي على الحاسوب (اختياري)

> **ملاحظة:** ملفا نموذج التشكيل (`docs/models/catt_eo.int8.onnx`) والمعجم العربي (`docs/models/arabic_lexicon.json`) مضمَّنان مسبقًا داخل المستودع، ويتعرّف عليهما التطبيق المحلي تلقائيًّا دون الحاجة لتنزيل يدوي.
>
> أما قراءة ملفات **PDF المصوّرة** في النسخة المحلية فتتطلب تثبيت **Tesseract OCR** مع حزمة اللغة العربية (`ara`)، و**Ghostscript** فقط في حال الرغبة في تصدير PDF قابل للبحث.

#### 1. على نظام Windows

1. **تثبيت Python (الإصدار 3.11 أو أحدث):**
   - نزّل Python من [python.org/downloads](https://www.python.org/downloads/) وتأكد أثناء التثبيت من تفعيل الخيار **`Add python.exe to PATH`**.
2. **تثبيت Tesseract OCR مع اللغة العربية (`ara`):**
   - نزّل المثبّت الرسمي لنظام Windows من [UB Mannheim Tesseract](https://github.com/UB-Mannheim/tesseract/wiki).
   - أثناء التثبيت افتح **`Additional language data (download)`** وحدّد **Arabic (`ara`)**، وأبقِ المسار الافتراضي `C:\Program Files\Tesseract-OCR` (يكتشفه `run.bat` تلقائيًّا).
3. **(اختياري) تثبيت Ghostscript** (لتصدير PDF قابل للبحث فقط):
   - نزّل النسخة 64-bit من [ghostscript.com](https://www.ghostscript.com/releases/gsdnld.html).
4. **تنزيل المشروع وتشغيله:**
   ```bat
   git clone https://github.com/aljazari1/altashkeel.git
   cd altashkeel
   run.bat
   ```
   *(أو نزّل المشروع كملف ZIP من GitHub، وفك الضغط، ثم انقر نقرًا مزدوجًا على **`run.bat`**).*
   سيقوم `run.bat` تلقائيًّا بإنشاء البيئة الافتراضية `.venv` وتثبيت الحزم المطلوبة من `requirements.txt` ثم فتح **تشكيلي** في متصفحك على `http://localhost:8501`.

---

#### 2. على نظام Linux

1. **تثبيت المتطلبات الأساسية والخطوط العربية:**

   **Ubuntu / Debian:**
   ```bash
   sudo apt update
   sudo apt install -y python3 python3-venv python3-pip tesseract-ocr tesseract-ocr-ara ghostscript fonts-hosny-amiri fonts-dejavu-core
   ```

   **Arch Linux / Manjaro:**
   ```bash
   sudo pacman -S --needed python tesseract tesseract-data-ara ghostscript ttf-dejavu
   ```

   **Fedora:**
   ```bash
   sudo dnf install -y python3 tesseract tesseract-langpack-ara ghostscript dejavu-sans-fonts
   ```

   *(إذا أردت أيضًا قراءة كتب تحتوي على الإنجليزية في النسخة المحلية، أضف حزمة `tesseract-ocr-eng` أو `tesseract-data-eng` أو `tesseract-langpack-eng`).*

2. **تنزيل المشروع وتشغيله:**
   ```bash
   git clone https://github.com/aljazari1/altashkeel.git
   cd altashkeel
   chmod +x run.sh
   ./run.sh
   ```

---

#### 3. على نظام macOS (Apple Silicon وIntel)

1. **تثبيت المتطلبات عبر Homebrew:**
   ```bash
   brew install python tesseract tesseract-lang ghostscript
   ```
   *(توفر حزمة `tesseract-lang` بيانات اللغة العربية `ara` تلقائيًّا، ويتعرّف التطبيق تلقائيًّا على مسار `/opt/homebrew` و`/usr/local`).*

2. **تنزيل المشروع وتشغيله:**
   ```bash
   git clone https://github.com/aljazari1/altashkeel.git
   cd altashkeel
   chmod +x run.sh
   ./run.sh
   ```

---

## هيكل المشروع

```text
altashkeel/
├── docs/                          # تطبيق الويب المباشر (منشور على GitHub Pages)
│   ├── index.html                 # واجهة تشكيلي العربية المبسّطة
│   ├── css/style.css              # التصميم والخطوط العربية (Cairo + Amiri)
│   ├── assets/                    # شعار الديناصور والأيقونة
│   ├── models/
│   │   ├── catt_eo.int8.onnx      # نموذج التشكيل العربي (Apache-2.0)
│   │   ├── arabic_lexicon.json    # المعجم العربي المجمّع (35k كلمة + 9.6k جذع)
│   │   └── LEXICON_ATTRIBUTION.md # إسناد وتراخيص المعجم والنموذج
│   └── js/
│       ├── app.js                 # وحدة التحكم والمعالجة المتوازية
│       ├── arabic_lexicon.js      # المعجم العربي وقواعد الضبط الصرفي والصوتي
│       ├── arabic_utils.js        # معالجة النصوص العربية والمقارنة
│       ├── pdf_engine.js          # تحليل PDF المتوازي وتجهيز الصفحات
│       ├── ocr_engine.js          # محرك القراءة المصوّرة المتوازي مع التحقق المعجمي
│       ├── tashkeel_engine.js     # محرك التشكيل والتخزين المؤقت
│       ├── tashkeel_worker.js     # الخيط الخلفي (Web Worker) للتشكيل دون تجميد الواجهة
│       └── exporters.js           # التصدير إلى DOCX وTXT وPDF
├── assets/screenshots/            # صور توضيحية من التطبيق لصفحة GitHub
├── app.py                         # نقطة تشغيل النسخة المحلية (Streamlit)
├── config.py                      # الإعدادات المركزية واكتشاف البيئة تلقائيًّا
├── requirements.txt               # حزم Python المتوافقة والمستقرة
├── run.bat                        # تشغيل سريع بضغطة واحدة لنظام Windows
├── run.sh                         # تشغيل سريع لنظامي Linux وmacOS
├── modules/                       # وحدات المعالجة المحلية
│   ├── arabic_lexicon.py          # المعجم العربي وتصحيح القراءة المصوّرة
│   ├── arabic_diacritizer.py      # التشكيل الآلي المحلي والقواعد اللغوية
│   ├── arabic_handler.py          # تنظيف النصوص العربية وRTL
│   ├── pdf_analyzer.py            # تحليل صفحات PDF
│   ├── pdf_extractor.py           # استخراج النص الرقمي والهجين
│   ├── image_processor.py         # تحسين صور الصفحات بأسلوب آمن للحروف العربية
│   ├── ocr_engine.py              # محرك Tesseract المحلي مع التحقق المعجمي
│   ├── document_exporter.py       # التصدير إلى DOCX وTXT وPDF مُشَكَّل
│   ├── pdf_exporter.py            # إنشاء PDF قابل للبحث
│   ├── file_manager.py            # إدارة الملفات المؤقتة ونقاط الحفظ
│   ├── models.py                  # نماذج البيانات
│   └── pipeline.py                # المنسّق الرئيسي للمعالجة بالدفعات
├── ui/                            # واجهة النسخة المحلية (Streamlit)
└── tests/                         # الاختبارات الآلية الشاملة
```

---

## تشغيل الاختبارات

بعد إنشاء البيئة الافتراضية `.venv` (تلقائيًّا عبر `run.sh` أو `run.bat`):

```bash
# Linux / macOS
.venv/bin/pytest -v tests/

# Windows
.venv\Scripts\pytest -v tests\
```

---

## حلول المشكلات الشائعة

| المشكلة | الحل |
| :--- | :--- |
| **أريد استخدام تشكيلي دون تثبيت أي برامج** | افتح النسخة المباشرة على المتصفح: [aljazari1.github.io/altashkeel](https://aljazari1.github.io/altashkeel/). |
| **لا تظهر حزمة اللغة العربية (`ara`) في النسخة المحلية** | تأكد من تثبيت `tesseract-ocr-ara` (Linux) أو تحديد `Arabic` في مثبّت Windows أو `tesseract-lang` (macOS)، أو ضع `ara.traineddata` داخل مجلد `tessdata/` في جذر المشروع. |
| **خطأ نقص الخط العربي عند تصدير PDF المُشَكَّل على Linux** | ثبّت `fonts-hosny-amiri` أو `fonts-dejavu-core` كما في تعليمات Linux أعلاه. |
| **الملف محميٌّ بكلمة مرور** | أدخل كلمة المرور المصرح بها في الحقل الذي يظهر تلقائيًّا؛ التطبيق يحترم حماية الملفات ولا يتجاوزها. |
| **بعض الكلمات النادرة أو الأعلام لم تُشَكَّل** | يمكنك خفض «مستوى الدقة المطلوب» من «خيارات إضافية» أو تعديل الحركات يدويًّا من شريط الحركات قبل التنزيل. |

---

## الخصوصية والمصادر المفتوحة

- تتم جميع العمليات محليًّا على جهازك أو داخل متصفحك فقط دون إرسال أي ملفات إلى الإنترنت.
- يعتمد المشروع على مكونات ومصادر لغوية مفتوحة المصدر: **CATT-EO** (Abjad AI، ترخيص Apache-2.0)، و**معجم آياسبيل (Ayaspell)** (GPL/LGPL/MPL)، و**الراموز الوسيط (Arramooz Al-Waseet)** (GPL)، و**wordfreq**، و**Tesseract**، و**PDF.js**، و**ONNX Runtime**.
