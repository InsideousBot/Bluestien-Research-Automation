"""Attachment text extraction.

Routes each attachment to the correct parser based on MIME type (with
filename extension as fallback). Returns plain UTF-8 text suitable for
inclusion in an evidence corpus.

Supported formats:
  PDF   → PyMuPDF (fitz); fallback to pdfplumber
  PPTX  → python-pptx
  DOCX  → python-docx
  Image → pytesseract OCR (Pillow)
  Text  → decode directly
"""

import io
import logging

log = logging.getLogger(__name__)

# MIME type sets for routing
_PDF_MIMES = {"application/pdf"}
_PPTX_MIMES = {
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "application/vnd.ms-powerpoint",
}
_DOCX_MIMES = {
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/msword",
}
_IMAGE_MIMES = {"image/png", "image/jpeg", "image/jpg", "image/tiff", "image/bmp", "image/webp"}


# ── Extractors ─────────────────────────────────────────────────────────────────

def _extract_pdf(content: bytes) -> str:
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(stream=content, filetype="pdf")
        return "\n".join(page.get_text() for page in doc)
    except Exception as primary_err:
        log.warning("PyMuPDF failed (%s); falling back to pdfplumber", primary_err)
        try:
            import pdfplumber
            with pdfplumber.open(io.BytesIO(content)) as pdf:
                return "\n".join(page.extract_text() or "" for page in pdf.pages)
        except Exception as fallback_err:
            log.error("pdfplumber also failed: %s", fallback_err)
            return ""


def _extract_pptx(content: bytes) -> str:
    try:
        from pptx import Presentation
        prs = Presentation(io.BytesIO(content))
        texts: list[str] = []
        for slide_num, slide in enumerate(prs.slides, start=1):
            slide_texts: list[str] = []
            for shape in slide.shapes:
                if hasattr(shape, "text") and shape.text.strip():
                    slide_texts.append(shape.text.strip())
            if slide_texts:
                texts.append(f"[Slide {slide_num}]\n" + "\n".join(slide_texts))
        return "\n\n".join(texts)
    except Exception as exc:
        log.error("PPTX extraction failed: %s", exc)
        return ""


def _extract_docx(content: bytes) -> str:
    try:
        import docx
        doc = docx.Document(io.BytesIO(content))
        return "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    except Exception as exc:
        log.error("DOCX extraction failed: %s", exc)
        return ""


def _extract_image_ocr(content: bytes) -> str:
    try:
        from PIL import Image
        import pytesseract
        img = Image.open(io.BytesIO(content))
        return pytesseract.image_to_string(img)
    except Exception as exc:
        log.warning("OCR failed: %s", exc)
        return ""


def _extract_plain(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


# ── Public interface ────────────────────────────────────────────────────────────

def extract_text(filename: str, mime_type: str, content: bytes) -> str:
    """Return extracted plain text from an attachment.

    Falls back on file extension if the MIME type is generic or missing.
    Returns an empty string if the format is unsupported or extraction fails.
    """
    if not content:
        return ""

    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if mime_type in _PDF_MIMES or ext == "pdf":
        return _extract_pdf(content)

    if mime_type in _PPTX_MIMES or ext in ("pptx", "ppt"):
        return _extract_pptx(content)

    if mime_type in _DOCX_MIMES or ext in ("docx", "doc"):
        return _extract_docx(content)

    if mime_type in _IMAGE_MIMES or ext in ("png", "jpg", "jpeg", "tiff", "bmp", "webp"):
        return _extract_image_ocr(content)

    if mime_type.startswith("text/") or ext in ("txt", "md", "csv"):
        return _extract_plain(content)

    log.warning("No extractor for %s (%s); skipping", filename, mime_type)
    return ""
