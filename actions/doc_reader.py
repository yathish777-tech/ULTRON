"""
Long PDF / Document "TL;DR & Ask" Reader for VISION.

Supports `.txt`, `.md`, `.log`, `.json`, `.csv`, and `.pdf` with ZERO new
third-party dependencies:
- If `file_path` is omitted, auto-picks the newest `.pdf`/`.txt`/`.md` in
  `%USERPROFILE%\\Downloads` (or OneDrive Desktop/Documents).
- Extracts text locally for plain text files (and attempts optional PDF libs if
  present), or sends raw PDF bytes to Gemini (`types.Part.from_bytes`) when no
  local PDF parser is installed — returning an honest message if encrypted or
  unreadable.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any, Callable, Optional
import zlib

from actions.clipboard_transform import _get_api_key
from memory.task_history import record_task

_MAX_TEXT_CHARS = 24000
_SUPPORTED_EXTS = (".pdf", ".txt", ".md")


def _strip_quotes(val: Optional[str]) -> str:
    txt = str(val or "").strip()
    while len(txt) >= 2 and ((txt[0] == '"' and txt[-1] == '"') or (txt[0] == "'" and txt[-1] == "'")):
        txt = txt[1:-1].strip()
    return txt


def find_latest_document(search_dirs: Optional[list[Path]] = None) -> Optional[Path]:
    """Return the most recently modified `.pdf`/`.txt`/`.md` in Downloads/Desktop/Documents."""
    if search_dirs is None:
        home = Path(os.path.expanduser("~"))
        dirs = [home / "Downloads", home / "Desktop", home / "Documents"]
        onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
        if onedrive:
            od = Path(onedrive)
            dirs.extend([od / "Desktop", od / "Documents"])
    else:
        dirs = list(search_dirs)

    newest: Optional[Path] = None
    newest_mtime = -1.0
    for d in dirs:
        if not d.is_dir():
            continue
        try:
            for entry in d.iterdir():
                if not entry.is_file() or entry.suffix.lower() not in _SUPPORTED_EXTS:
                    continue
                mt = entry.stat().st_mtime
                if mt > newest_mtime:
                    newest_mtime = mt
                    newest = entry
        except OSError:
            continue
    return newest


def _extract_pdf_text_stdlib(data: bytes) -> str:
    """
    Lightweight best-effort PDF text extractor using stdlib `zlib` (handles
    simple uncompressed/FlateDecode literal strings without external libs).
    """
    chunks: list[str] = []
    # Decompress FlateDecode streams if present
    for m in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", data, re.DOTALL):
        raw = m.group(1)
        try:
            dec = zlib.decompress(raw)
        except Exception:
            dec = raw
        if b"BT" not in dec and b"Tj" not in dec and b"TJ" not in dec:
            continue
        for lit in re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)", dec):
            try:
                txt = lit.decode("latin-1", errors="ignore")
                txt = txt.replace(r"\(", "(").replace(r"\)", ")").replace(r"\n", " ").strip()
                if txt and any(ch.isalpha() for ch in txt):
                    chunks.append(txt)
            except Exception:
                continue
    return re.sub(r"\s+", " ", " ".join(chunks)).strip()


def _extract_text_from_file(path: Path) -> tuple[str, Optional[bytes]]:
    """
    Return `(extracted_text, pdf_bytes_for_gemini_if_needed)`.
    """
    ext = path.suffix.lower()
    if ext in (".txt", ".md", ".log", ".csv", ".json", ".py"):
        text = path.read_text(encoding="utf-8", errors="replace").strip()
        return text[:_MAX_TEXT_CHARS], None

    if ext == ".pdf":
        # Check optional PDF libraries first if ever installed
        for mod_name in ("pypdf", "PyPDF2"):
            try:
                mod = __import__(mod_name)
                reader = mod.PdfReader(str(path))
                if getattr(reader, "is_encrypted", False):
                    raise RuntimeError("This PDF is password-encrypted.")
                pages = [(p.extract_text() or "") for p in reader.pages[:40]]
                txt = "\n".join(pages).strip()
                if txt:
                    return txt[:_MAX_TEXT_CHARS], None
            except RuntimeError:
                raise
            except Exception:
                pass

        raw_bytes = path.read_bytes()
        if b"/Encrypt" in raw_bytes:
            raise RuntimeError("This PDF appears to be encrypted or password-protected.")
        stdlib_txt = _extract_pdf_text_stdlib(raw_bytes)
        if len(stdlib_txt) >= 80:
            return stdlib_txt[:_MAX_TEXT_CHARS], None
        # Pass raw PDF bytes for Gemini multimodal reading (up to 15 MB)
        if len(raw_bytes) <= 15 * 1024 * 1024:
            return "", raw_bytes
        return "", None

    # Generic fallback
    return path.read_text(encoding="utf-8", errors="replace").strip()[:_MAX_TEXT_CHARS], None


def _summarize_with_gemini(prompt: str, text: str, pdf_bytes: Optional[bytes], filename: str) -> str:
    api_key = _get_api_key()
    if not api_key:
        raise RuntimeError("Missing gemini_api_key in config/api_keys.json")
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    sys_rule = (
        f"Document: '{filename}'.\n"
        f"{prompt}\n"
        "Keep the answer concise and spoken-friendly in English, or Tamil if the question is in Tamil. "
        "Do NOT use Indonesian, Malay, Hindi, or any other language."
    )
    contents: list[Any]
    if pdf_bytes is not None:
        contents = [
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            sys_rule,
        ]
    else:
        contents = [f"{sys_rule}\n\n---\n{text[:_MAX_TEXT_CHARS]}"]

    resp = client.models.generate_content(model="gemini-3.5-flash-lite", contents=contents)
    out = (getattr(resp, "text", "") or "").strip()
    if not out:
        raise RuntimeError("Empty response from Gemini.")
    return out


def read_document(
    file_path: Optional[str] = None,
    question: Optional[str] = None,
    player: Any = None,
    summarizer: Optional[Callable[[str, str, Optional[bytes], str], str]] = None,
    search_dirs: Optional[list[Path]] = None,
) -> str:
    """
    Read and summarize (or answer a question about) a PDF, TXT, or MD document.
    Auto-picks the newest document in Downloads/Desktop/Documents when `file_path` is omitted.
    """
    clean_fp = _strip_quotes(file_path)
    if clean_fp:
        target = Path(clean_fp)
        if not target.is_file():
            msg = f"Document not found: '{clean_fp}'."
            record_task("doc_reader", "Not Complete", detail=f"not found: {target.name}")
            return msg
    else:
        target = find_latest_document(search_dirs=search_dirs)
        if target is None:
            msg = "I couldn't find any recent PDF, TXT, or MD document in Downloads, Desktop, or Documents."
            record_task("doc_reader", "Not Complete", detail="no recent document")
            return msg

    try:
        text, pdf_bytes = _extract_text_from_file(target)
    except Exception as exc:
        msg = f"Could not read '{target.name}': {exc}"
        record_task("doc_reader", "Not Complete", detail=str(exc)[:100])
        return msg

    if not text and pdf_bytes is None:
        msg = f"'{target.name}' has no readable text (it may be empty, scanned, or too large)."
        record_task("doc_reader", "Not Complete", detail="no extractable text")
        return msg

    prompt = (question or "").strip() or "Give a crisp 3-bullet TL;DR summary of the key points."
    gen = summarizer or _summarize_with_gemini
    try:
        answer = gen(prompt, text, pdf_bytes, target.name).strip()
    except Exception as exc:
        msg = f"Document summary failed for '{target.name}': {exc}"
        record_task("doc_reader", "Not Complete", detail=str(exc)[:100])
        return msg

    if player is not None and hasattr(player, "write_log"):
        try:
            player.write_log(f"SYS: [DOC_READER] Read '{target.name}'")
        except Exception:
            pass
    record_task("doc_reader", "Complete", detail=target.name[:80])
    return f"{target.name}: {answer}"
