/* مُصدِّرات الملفات: مستند وورد (DOCX) وملف نصي (TXT) وPDF قابل للبحث وPDF مُشَكَّل */

import { escapeHtml, isRtlText } from "./arabic_utils.js";

const ARABIC_RUN_RE = /([\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF\uFB50-\uFDFF\uFE70-\uFEFF]+)/;

export function triggerDownload(blob, filename) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

export function exportTxt(pages, filename, includePageHeaders = true) {
  const chunks = pages.map((pg) => {
    const parts = [];
    if (includePageHeaders) {
      parts.push(`==================== صفحة ${pg.pageNumber} ====================`);
    }
    if (pg.status === "failed") {
      parts.push(`[تعذّرت قراءة الصفحة ${pg.pageNumber} — ${pg.error || "خطأ غير معروف"}]`);
    } else if (pg.status === "blank" || !pg.text?.trim()) {
      parts.push(`[صفحة فارغة — الصفحة ${pg.pageNumber}]`);
    } else {
      parts.push(pg.text.trim());
    }
    return parts.join("\n\n");
  });
  const content = chunks.join("\n\n\n") + "\n";
  const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
  triggerDownload(blob, filename);
}

export async function exportDocx(pages, filename, options = {}) {
  const { includePageHeaders = true, includePageBreaks = true, title = "تشكيلي" } = options;
  const docxLib = window.docx;
  if (!docxLib) throw new Error("تعذّر تجهيز أداة تصدير وورد.");

  const { Document, Packer, Paragraph, TextRun, AlignmentType, PageBreak } = docxLib;
  const children = [];

  pages.forEach((pg, idx) => {
    if (idx > 0 && includePageBreaks) {
      children.push(new Paragraph({ children: [new PageBreak()] }));
    }

    if (includePageHeaders) {
      children.push(
        new Paragraph({
          alignment: AlignmentType.CENTER,
          bidirectional: true,
          spacing: { after: 140 },
          children: [
            new TextRun({
              text: `— صفحة ${pg.pageNumber} —`,
              size: 18,
              color: "64748B",
              rightToLeft: true,
              font: "Arial",
            }),
          ],
        })
      );
    }

    if (pg.status === "failed") {
      children.push(
        new Paragraph({
          alignment: AlignmentType.RIGHT,
          bidirectional: true,
          children: [
            new TextRun({
              text: `[تعذّرت قراءة الصفحة ${pg.pageNumber} — ${pg.error || "خطأ"}]`,
              bold: true,
              color: "991B1B",
              rightToLeft: true,
              font: "Arial",
              size: 22,
            }),
          ],
        })
      );
      return;
    }

    const body = (pg.text || "").trim();
    if (pg.status === "blank" || !body) {
      children.push(
        new Paragraph({
          alignment: AlignmentType.CENTER,
          bidirectional: true,
          children: [
            new TextRun({
              text: `[صفحة فارغة — ${pg.pageNumber}]`,
              color: "88958E",
              rightToLeft: true,
              font: "Arial",
              size: 20,
            }),
          ],
        })
      );
      return;
    }

    const paragraphs = body.split(/\n{2,}/);
    for (const para of paragraphs) {
      const cleaned = para.trim();
      if (!cleaned) continue;
      const rtl = isRtlText(cleaned);
      const runs = [];
      const lines = cleaned.split("\n");

      lines.forEach((line, lIdx) => {
        if (lIdx > 0) runs.push(new TextRun({ break: 1 }));
        const segs = line.split(ARABIC_RUN_RE);
        for (const seg of segs) {
          if (!seg) continue;
          const isAr = ARABIC_RUN_RE.test(seg);
          runs.push(
            new TextRun({
              text: seg,
              rightToLeft: isAr,
              font: isAr ? "Arial" : "Calibri",
              size: 24,
            })
          );
        }
      });

      children.push(
        new Paragraph({
          alignment: rtl ? AlignmentType.RIGHT : AlignmentType.LEFT,
          bidirectional: rtl,
          spacing: { after: 140, line: 300 },
          children: runs,
        })
      );
    }
  });

  const doc = new Document({
    creator: "تشكيلي",
    title,
    description: "أُنشئ بواسطة تشكيلي.",
    sections: [{ children }],
  });

  const blob = await Packer.toBlob(doc);
  triggerDownload(blob, filename);
}

export async function buildMergedSearchablePdf(originalPdfBytes, pageResults) {
  const PDFLib = window.PDFLib;
  if (!PDFLib) throw new Error("تعذّر تجهيز أداة PDF.");

  const { PDFDocument } = PDFLib;
  const srcDoc = await PDFDocument.load(originalPdfBytes, { ignoreEncryption: true });
  const outDoc = await PDFDocument.create();
  outDoc.setProducer("تشكيلي");
  outDoc.setCreator("تشكيلي");

  for (const res of pageResults) {
    if (res.pdfBytes && res.pdfBytes.length > 0) {
      try {
        const ocrPageDoc = await PDFDocument.load(res.pdfBytes);
        const copied = await outDoc.copyPages(ocrPageDoc, [0]);
        outDoc.addPage(copied[0]);
        continue;
      } catch (_) {}
    }
    const idx = res.pageNumber - 1;
    if (idx >= 0 && idx < srcDoc.getPageCount()) {
      const copied = await outDoc.copyPages(srcDoc, [idx]);
      outDoc.addPage(copied[0]);
    }
  }

  return await outDoc.save();
}

export function openDiacritizedPrintPdf(pages, title = "تشكيلي", isDiacritized = true) {
  const win = window.open("", "_blank");
  if (!win) {
    alert("يرجى السماح بالنوافذ المنبثقة لحفظ ملف PDF.");
    return;
  }

  const bodyHtml = pages
    .map((pg) => {
      const dir = isRtlText(pg.text || "") ? "rtl" : "ltr";
      const paras = (pg.text || "")
        .split(/\n{2,}/)
        .filter((p) => p.trim())
        .map((p) => `<p dir="${dir}">${escapeHtml(p).replace(/\n/g, "<br>")}</p>`)
        .join("");
      const hdr = pages.length > 1 ? `<div class="page-hdr">— صفحة ${pg.pageNumber} —</div>` : "";
      return `
        <section class="page-block">
          ${hdr}
          ${paras || "<p class='blank'>[صفحة فارغة]</p>"}
        </section>
      `;
    })
    .join("");

  const suffix = isDiacritized ? " — مُشَكَّل" : "";
  win.document.write(`<!DOCTYPE html>
<html lang="ar" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <title>${escapeHtml(title)}${suffix}</title>
  <link href="https://fonts.googleapis.com/css2?family=Amiri:wght@400;700&family=Cairo:wght@400;700&display=swap" rel="stylesheet">
  <style>
    @page { size: A4; margin: 18mm; }
    body { font-family: 'Amiri', 'Cairo', 'Tahoma', serif; color: #111; line-height: 2.15; font-size: 14pt; margin: 0; padding: 12px; }
    .toolbar { background: #1e5c3e; color: #fff; padding: 10px 16px; border-radius: 10px; margin-bottom: 18px; display: flex; justify-content: space-between; align-items: center; font-family: 'Cairo', sans-serif; font-size: 14px; }
    .toolbar button { background: #f5b942; color: #111; border: none; border-radius: 8px; padding: 6px 16px; font-weight: 800; cursor: pointer; font-family: inherit; }
    .page-block { page-break-after: always; margin-bottom: 24px; }
    .page-block:last-child { page-break-after: auto; }
    .page-hdr { text-align: center; font-family: 'Cairo', sans-serif; font-size: 10pt; color: #555; border-bottom: 1px solid #ddd; padding-bottom: 4px; margin-bottom: 12px; }
    p { margin: 0 0 12px 0; unicode-bidi: plaintext; }
    .blank { text-align: center; color: #888; }
    @media print { .toolbar { display: none; } body { padding: 0; } }
  </style>
</head>
<body>
  <div class="toolbar">
    <span>تشكيلي — جاهز للحفظ بصيغة PDF</span>
    <button onclick="window.print()">حفظ / طباعة PDF</button>
  </div>
  ${bodyHtml}
</body>
</html>`);
  win.document.close();
}
