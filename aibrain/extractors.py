"""Turn source files into plain text (markdown-ish, keeping headings, slides, pages and tables).

Office formats (docx, pptx, xlsx) are zip archives of XML and are parsed with the standard
library. PDFs use pypdf, with local OCR fallback (pdftoppm + tesseract) for scanned pages.
Images (PNG, JPEG, WebP, TIFF, BMP, GIF) are read locally with tesseract when installed.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import os
import re
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from functools import lru_cache
from html.parser import HTMLParser
from pathlib import Path
from xml.etree import ElementTree as ET

TEXT_EXTENSIONS = {
    ".md", ".markdown", ".txt", ".rst", ".org", ".csv", ".tsv", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".xml", ".log",
    ".py", ".js", ".ts", ".tsx", ".jsx", ".java", ".kt", ".c", ".h", ".cpp", ".hpp", ".cs",
    ".go", ".rs", ".rb", ".php", ".swift", ".lua", ".sh", ".sql", ".gd", ".shader",
}
IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp", ".gif"}
AUDIO_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus", ".wma"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".avi", ".m4v"}
MAX_SHEET_ROWS = 2000
MAX_OCR_PAGES = 50
MIN_PAGE_CHARS = 15  # PDF pages with fewer non-whitespace chars are treated as scanned images
DEFAULT_OCR_LANGS = "eng+deu"

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
PR = "{http://schemas.openxmlformats.org/package/2006/relationships}"


def guess_mime(path: Path) -> str:
    return mimetypes.guess_type(path.name)[0] or "application/octet-stream"


def extract_text(path: Path) -> str | None:
    """Return the file's text, or None if it has no extractable text (unsupported type,
    scanned PDF without OCR available, corrupt file)."""
    ext = path.suffix.lower()
    handler = {".pdf": _pdf, ".docx": _docx, ".pptx": _pptx, ".xlsx": _xlsx,
               ".html": _html, ".htm": _html}.get(ext)
    try:
        if handler:
            text = handler(path)
        elif ext in IMAGE_EXTENSIONS:
            text = _extract_image(path)
        elif ext in AUDIO_EXTENSIONS or ext in VIDEO_EXTENSIONS:
            text = _transcribe_media(path)
        elif ext in TEXT_EXTENSIONS or guess_mime(path).startswith("text/"):
            text = _read_text(path)
        else:
            return None
    except Exception:  # corrupt or encrypted files: treat as "no text", never crash ingestion
        return None
    text = re.sub(r"\n{3,}", "\n\n", text or "").strip()
    return text + "\n" if text else None


# --------------------------------------------------------------------------- OCR

@lru_cache(maxsize=4)
def _installed_ocr_langs(binary: str) -> tuple[str, ...]:
    try:
        proc = subprocess.run([binary, "--list-langs"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.TimeoutExpired):
        return ()
    if proc.returncode != 0:
        return ()
    langs = []
    for line in proc.stdout.splitlines()[1:]:
        code = line.strip()
        if code and code != "osd":
            langs.append(code)
    return tuple(langs)


def _select_ocr_langs(binary: str) -> str | None:
    installed = set(_installed_ocr_langs(binary))
    if not installed:
        return None
    wanted = [x.strip() for x in (os.environ.get("BRAIN_OCR_LANGS") or DEFAULT_OCR_LANGS).split("+") if x.strip()]
    chosen = [lang for lang in wanted if lang in installed]
    if chosen:
        return "+".join(chosen)
    return "eng" if "eng" in installed else sorted(installed)[0]


def _ocr_image(path: Path, timeout: int = 60) -> str | None:
    """Run local Tesseract OCR on an image file. Returns None if Tesseract isn't installed or finds no text."""
    binary = shutil.which("tesseract")
    if not binary:
        return None
    langs = _select_ocr_langs(binary)
    cmd = [binary, str(path), "stdout", "--psm", "3"]
    if langs:
        cmd += ["-l", langs]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    text = proc.stdout.strip()
    return text or None


def _extract_image(path: Path) -> str | None:
    """Extract text from an image with local Tesseract OCR, plus optional vision model description
    when BRAIN_VISION_URL + BRAIN_VISION_MODEL are configured (e.g. a local Ollama vision model)."""
    ocr = _ocr_image(path)
    vision = _describe_image(path) if (not ocr or len(ocr.strip()) < 20) else None
    parts = []
    if vision:
        parts.append(f"## Image description\n\n{vision}")
    if ocr:
        parts.append(f"## Extracted text (OCR)\n\n{ocr}" if vision else ocr)
    return "\n\n".join(parts) if parts else None


def _describe_image(path: Path, timeout: int = 60) -> str | None:
    """Optional vision description through an OpenAI-compatible chat/completions endpoint
    (enabled only when BRAIN_VISION_URL and BRAIN_VISION_MODEL are set)."""
    url = (os.environ.get("BRAIN_VISION_URL") or "").strip().rstrip("/")
    model = (os.environ.get("BRAIN_VISION_MODEL") or "").strip()
    if not url or not model:
        return None
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"
    try:
        raw = path.read_bytes()
        if len(raw) > 20_000_000:
            return None
        b64 = base64.b64encode(raw).decode("ascii")
        mime = guess_mime(path)
        payload = json.dumps({
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": "Describe this image concisely and factually for a personal knowledge base. Include any visible labels, objects, scenes, or diagrams."},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }],
            "max_tokens": 500,
        }).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        api_key = (os.environ.get("BRAIN_VISION_API_KEY") or "").strip()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        content = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip()
        return content or None
    except Exception:
        return None


def _transcribe_faster_whisper(audio_path: Path) -> str | None:
    """Optional local transcription via the `faster-whisper` Python library if installed."""
    try:
        from faster_whisper import WhisperModel  # type: ignore[import-not-found]
    except ImportError:
        return None
    model_name = (os.environ.get("BRAIN_WHISPER_MODEL") or "base").strip()
    try:
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(audio_path))
        text = " ".join(s.text.strip() for s in segments if s.text and s.text.strip()).strip()
        return text or None
    except Exception:
        return None


def _transcribe_api(audio_path: Path, timeout: int = 120) -> str | None:
    """Optional OpenAI-compatible /audio/transcriptions HTTP endpoint.
    Enabled when BRAIN_TRANSCRIBE_URL is set, or BRAIN_TRANSCRIBE_API=1 with OPENAI_API_KEY."""
    url = (os.environ.get("BRAIN_TRANSCRIBE_URL") or "").strip().rstrip("/")
    api_key = (os.environ.get("BRAIN_TRANSCRIBE_API_KEY") or os.environ.get("OPENAI_API_KEY") or "").strip()
    if not url:
        if os.environ.get("BRAIN_TRANSCRIBE_API", "").lower() not in ("1", "true", "yes") or not api_key:
            return None
        url = "https://api.openai.com/v1/audio/transcriptions"
    elif not url.endswith("/audio/transcriptions"):
        url = f"{url}/audio/transcriptions"
    model = (os.environ.get("BRAIN_TRANSCRIBE_MODEL") or "whisper-1").strip()
    try:
        raw = audio_path.read_bytes()
        if not raw or len(raw) > 25_000_000:
            return None
        boundary = f"----AiBrainBoundary{os.urandom(8).hex()}"
        mime = guess_mime(audio_path)
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\n{model}\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{audio_path.name}"\r\n'
            f"Content-Type: {mime}\r\n\r\n"
        ).encode("utf-8") + raw + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        text = str(data.get("text") or "").strip()
        return text or None
    except Exception:
        return None


def _transcribe_media(path: Path, timeout: int = 600) -> str | None:
    """Transcribe audio or video using local whisper CLI, faster-whisper, or an optional
    OpenAI-compatible transcription endpoint (with ffmpeg audio extraction for video files)."""
    ext = path.suffix.lower()
    whisper = shutil.which("whisper") or shutil.which("whisper-cli") or shutil.which("whisper-cpp")
    with tempfile.TemporaryDirectory(prefix="brain-media-") as td:
        audio_path = path
        if ext in VIDEO_EXTENSIONS:
            ffmpeg = shutil.which("ffmpeg")
            if not ffmpeg:
                return None
            wav = Path(td) / "audio.wav"
            try:
                proc = subprocess.run([ffmpeg, "-y", "-i", str(path), "-vn", "-ac", "1", "-ar", "16000", str(wav)],
                                      capture_output=True, text=True, timeout=timeout)
            except (OSError, subprocess.TimeoutExpired):
                return None
            if proc.returncode != 0 or not wav.is_file():
                return None
            audio_path = wav
        if whisper:
            base = Path(whisper).name.lower()
            model = (os.environ.get("BRAIN_WHISPER_MODEL") or "base").strip()
            if "whisper-cli" in base or "whisper-cpp" in base:
                out_prefix = Path(td) / "out"
                cmd = [whisper, "-f", str(audio_path), "-otxt", "-of", str(out_prefix)]
                if os.environ.get("BRAIN_WHISPER_MODEL"):
                    cmd += ["-m", model]
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
                except (OSError, subprocess.TimeoutExpired):
                    proc = None
                if proc and proc.returncode == 0:
                    txt = out_prefix.with_suffix(".txt")
                    if txt.is_file():
                        out = txt.read_text(encoding="utf-8", errors="replace").strip()
                        if out:
                            return out
                    if proc.stdout.strip():
                        return proc.stdout.strip()
            else:
                cmd = [whisper, str(audio_path), "--model", model, "--output_format", "txt", "--output_dir", td]
                try:
                    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
                except (OSError, subprocess.TimeoutExpired):
                    proc = None
                if proc and proc.returncode == 0:
                    txt = Path(td) / f"{audio_path.stem}.txt"
                    if txt.is_file():
                        out = txt.read_text(encoding="utf-8", errors="replace").strip()
                        if out:
                            return out
                    if proc.stdout.strip():
                        return proc.stdout.strip()
        fw = _transcribe_faster_whisper(audio_path)
        if fw:
            return fw
        return _transcribe_api(audio_path)


def _ocr_pdf_page(path: Path, page_num: int) -> str | None:
    """Render one scanned PDF page with pdftoppm and OCR it with Tesseract."""
    pdftoppm = shutil.which("pdftoppm")
    if not pdftoppm or not shutil.which("tesseract"):
        return None
    with tempfile.TemporaryDirectory(prefix="brain-ocr-") as td:
        prefix = Path(td) / "page"
        try:
            proc = subprocess.run([pdftoppm, "-png", "-r", "250", "-f", str(page_num), "-l", str(page_num),
                                   str(path), str(prefix)], capture_output=True, text=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if proc.returncode != 0:
            return None
        images = sorted(Path(td).glob("page*.png"))
        if not images:
            return None
        return _ocr_image(images[0])


def _read_text(path: Path) -> str:
    data = path.read_bytes()
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode("latin-1")


# --------------------------------------------------------------------------- PDF

def _pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(path)
    if reader.is_encrypted and not reader.decrypt(""):
        return ""
    pages = []
    ocr_used = 0
    for i, page in enumerate(reader.pages, 1):
        text = (page.extract_text() or "").strip()
        if len(re.sub(r"\s+", "", text)) < MIN_PAGE_CHARS and ocr_used < MAX_OCR_PAGES:
            ocr = _ocr_pdf_page(path, i)
            if ocr:
                text = ocr
                ocr_used += 1
        if text:
            pages.append(f"## Page {i}\n\n{text}")
    return "\n\n".join(pages)


# -------------------------------------------------------------------------- DOCX

def _docx_paragraph(p: ET.Element) -> str:
    parts = []
    for node in p.iter():
        if node.tag == f"{W}t":
            parts.append(node.text or "")
        elif node.tag == f"{W}tab":
            parts.append("\t")
        elif node.tag in (f"{W}br", f"{W}cr"):
            parts.append("\n")
    text = "".join(parts).strip()
    style = p.find(f"{W}pPr/{W}pStyle")
    if text and style is not None:
        m = re.match(r"(?i)heading\s*(\d)", style.get(f"{W}val", ""))
        if m:
            return f"{'#' * min(int(m.group(1)), 6)} {text}"
        if style.get(f"{W}val", "").lower() == "title":
            return f"# {text}"
    if text and p.find(f"{W}pPr/{W}numPr") is not None:
        return f"- {text}"
    return text


def _docx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(f"{W}body")
    blocks = []
    for child in body if body is not None else []:
        if child.tag == f"{W}p":
            blocks.append(_docx_paragraph(child))
        elif child.tag == f"{W}tbl":
            for row in child.iter(f"{W}tr"):
                cells = [" ".join(filter(None, (_docx_paragraph(p) for p in tc.iter(f"{W}p"))))
                         for tc in row.iter(f"{W}tc")]
                blocks.append("| " + " | ".join(cells) + " |")
    return "\n\n".join(b for b in blocks if b)


# -------------------------------------------------------------------------- PPTX

def _numbered(names: list[str], pattern: str) -> list[str]:
    found = [(int(m.group(1)), n) for n in names if (m := re.fullmatch(pattern, n))]
    return [n for _, n in sorted(found)]


def _drawing_paragraphs(xml: bytes) -> list[str]:
    root = ET.fromstring(xml)
    out = []
    for p in root.iter(f"{A}p"):
        text = "".join(t.text or "" for t in p.iter(f"{A}t")).strip()
        if text:
            out.append(text)
    return out


def _pptx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        slides = []
        for i, name in enumerate(_numbered(names, r"ppt/slides/slide(\d+)\.xml"), 1):
            parts = [f"## Slide {i}", *_drawing_paragraphs(z.read(name))]
            notes = f"ppt/notesSlides/notesSlide{name.rsplit('slide', 1)[1]}"
            if notes in names:
                text = [t for t in _drawing_paragraphs(z.read(notes)) if not t.isdigit()]
                if text:
                    parts.append("Notes: " + " ".join(text))
            slides.append("\n\n".join(parts))
    return "\n\n".join(slides)


# -------------------------------------------------------------------------- XLSX

def _col_index(ref: str | None) -> int | None:
    """Convert an Excel cell reference like 'C12' to a 0-based column index (2)."""
    if not ref:
        return None
    m = re.match(r"^([A-Za-z]+)", ref)
    if not m:
        return None
    idx = 0
    for ch in m.group(1).upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _xlsx(path: Path) -> str:
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        shared = []
        if "xl/sharedStrings.xml" in names:
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{S}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{S}t")))
        rels = {}
        if "xl/_rels/workbook.xml.rels" in names:
            for rel in ET.fromstring(z.read("xl/_rels/workbook.xml.rels")).iter(f"{PR}Relationship"):
                rels[rel.get("Id")] = "xl/" + rel.get("Target", "").lstrip("/").removeprefix("xl/")
        sheets = []
        for sheet in ET.fromstring(z.read("xl/workbook.xml")).iter(f"{S}sheet"):
            target = rels.get(sheet.get(f"{R}id"))
            if target in names:
                sheets.append((sheet.get("name", "Sheet"), target))

        out = []
        for name, target in sheets:
            rows = []
            for row in ET.fromstring(z.read(target)).iter(f"{S}row"):
                cells: list[str] = []
                for c in row.iter(f"{S}c"):
                    col = _col_index(c.get("r"))
                    if col is not None and col > len(cells):
                        cells.extend([""] * (col - len(cells)))
                    kind, v = c.get("t"), c.find(f"{S}v")
                    if kind == "s" and v is not None and v.text and v.text.isdigit() and int(v.text) < len(shared):
                        val = shared[int(v.text)]
                    elif kind == "inlineStr":
                        val = "".join(t.text or "" for t in c.iter(f"{S}t"))
                    elif kind == "b" and v is not None:
                        val = "TRUE" if v.text == "1" else "FALSE"
                    else:
                        val = v.text if v is not None and v.text else ""
                    val = val.replace("|", "\\|").replace("\n", " ")
                    if col is not None and col < len(cells):
                        cells[col] = val
                    else:
                        cells.append(val)
                while cells and cells[-1] == "":
                    cells.pop()
                if any(cells):
                    rows.append("| " + " | ".join(cells) + " |")
                if len(rows) >= MAX_SHEET_ROWS:
                    rows.append(f"(truncated after {MAX_SHEET_ROWS} rows)")
                    break
            out.append(f"## Sheet: {name}\n\n" + "\n".join(rows))
    return "\n\n".join(out)


# -------------------------------------------------------------------------- HTML

class _HtmlText(HTMLParser):
    BLOCK = {"p", "div", "br", "li", "tr", "section", "article", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
    SKIP = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skipping += 1
        elif tag in self.BLOCK:
            self.parts.append("\n")
            if tag[0] == "h" and tag[1:].isdigit():
                self.parts.append("#" * int(tag[1:]) + " ")
            elif tag == "li":
                self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in self.SKIP:
            self.skipping = max(0, self.skipping - 1)
        elif tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skipping:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _HtmlText()
    parser.feed(html)
    lines = (re.sub(r"[ \t]+", " ", line).strip() for line in "".join(parser.parts).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def _html(path: Path) -> str:
    return html_to_text(_read_text(path))
