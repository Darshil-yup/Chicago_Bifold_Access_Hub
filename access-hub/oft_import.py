"""
Read an Outlook template (.oft), an Outlook message (.msg), an .html/.htm page or a text file, and hand back what a Hub mail template needs:
the subject, the body as HTML and as text, and the pictures inside it.

An .oft/.msg is an OLE "compound file". Outlook keeps the message body in up to three places: plain text, HTML, and compressed RTF (which is
how an HTML message made in Outlook is usually stored, with the HTML wrapped inside). All three are tried, best first.
"""
from __future__ import annotations

import base64
import html as _html
import re
import struct
from typing import Any, Optional

MAX_BYTES = 12 * 1024 * 1024
_OLE_MAGIC = bytes.fromhex("d0cf11e0a1b11ae1")

_INIT_DICT = (b"{\\rtf1\\ansi\\mac\\deff0\\deftab720{\\fonttbl;}{\\f0\\fnil \\froman \\fswiss \\fmodern \\fscript \\fdecor MS Sans SerifSymbolArial"
              b"Times New RomanCourier{\\colortbl\\red0\\green0\\blue0\r\n\\par \\pard\\plain\\f0\\fs20\\b\\i\\u\\tab\\tx")


class TemplateFileError(ValueError):
    pass


def decompress_rtf(data: bytes) -> bytes:
    """Outlook's compressed RTF ("LZFu"): a 16-byte header, then literals and back-references into a 4 KB window."""
    if len(data) < 16:
        raise TemplateFileError("the message body is cut short")
    comp_size, raw_size, magic, _crc = struct.unpack("<IIII", data[:16])
    src = data[16:]
    if magic == 0x414C454D:                       # "MELA": stored, not compressed
        return src[:raw_size]
    if magic != 0x75465A4C:                       # "LZFu"
        raise TemplateFileError("the message body is in a format this tool does not read")
    window = bytearray(4096)
    window[:len(_INIT_DICT)] = _INIT_DICT
    w = len(_INIT_DICT)
    out = bytearray()
    i = 0
    while i < len(src) and len(out) < raw_size:
        ctrl = src[i]
        i += 1
        for bit in range(8):
            if len(out) >= raw_size or i >= len(src):
                break
            if ctrl & (1 << bit):
                if i + 1 >= len(src) + 0 and i + 1 > len(src) - 1 + 1:
                    break
                hi, lo = src[i], src[i + 1]
                i += 2
                off = (hi << 4) | (lo >> 4)
                length = (lo & 0x0F) + 2
                if off == w:                      # the end marker
                    return bytes(out)
                for k in range(length):
                    c = window[(off + k) % 4096]
                    out.append(c)
                    window[w] = c
                    w = (w + 1) % 4096
            else:
                c = src[i]
                i += 1
                out.append(c)
                window[w] = c
                w = (w + 1) % 4096
    return bytes(out)


def _rtf_text_and_html(rtf: bytes) -> tuple[Optional[str], str]:
    """(the HTML wrapped inside the RTF if there is one, the plain text either way)."""
    s = rtf.decode("latin-1")
    encapsulated = "\\fromhtml" in s
    html_parts: list[str] = []
    text_parts: list[str] = []
    stack: list[dict] = []
    cur = {"skip": False, "htmlrtf": False, "tag": False}
    i, n = 0, len(s)
    skip_dests = {"fonttbl", "colortbl", "stylesheet", "info", "pict", "header", "footer", "generator", "listtable", "listoverridetable", "rsidtbl", "latentstyles"}
    uc_skip = 0
    while i < n:
        ch = s[i]
        if ch == "{":
            stack.append(dict(cur))
            i += 1
            if s.startswith("\\*", i):
                m = re.match(r"\\\*\s*\\([a-zA-Z]+)", s[i:i + 40])
                if m and m.group(1) == "htmltag":
                    cur["tag"] = True
                else:
                    cur["skip"] = True
            continue
        if ch == "}":
            if stack:
                cur = stack.pop()
            i += 1
            continue
        if ch == "\\":
            m = re.match(r"\\([a-zA-Z]+)(-?\d+)? ?", s[i:i + 40])
            if m:
                word, arg = m.group(1), m.group(2)
                i += m.end()
                if word in skip_dests:
                    cur["skip"] = True
                elif word == "htmlrtf":
                    cur["htmlrtf"] = arg != "0"
                elif word in ("par", "line") and not cur["skip"] and not encapsulated:
                    text_parts.append("\n")
                elif word == "tab" and not cur["skip"] and not encapsulated:
                    text_parts.append("\t")
                elif word == "u" and arg is not None and not cur["skip"]:
                    c = chr(int(arg) % 65536)
                    if not cur["htmlrtf"] or cur["tag"]:
                        (html_parts if encapsulated else text_parts).append(c)
                    text_parts.append(c) if encapsulated and not cur["tag"] else None
                    i += 1 if i < n and s[i] == "?" else 0
                continue
            if i + 1 < n and s[i + 1] == "'":
                try:
                    c = bytes([int(s[i + 2:i + 4], 16)]).decode("cp1252", "replace")
                except ValueError:
                    c = ""
                i += 4
                if not cur["skip"] and (not cur["htmlrtf"] or cur["tag"]):
                    (html_parts if encapsulated else text_parts).append(c)
                    if encapsulated and not cur["tag"]:
                        text_parts.append(c)
                continue
            if i + 1 < n:
                c = s[i + 1]
                i += 2
                if c in "\\{}" and not cur["skip"] and (not cur["htmlrtf"] or cur["tag"]):
                    (html_parts if encapsulated else text_parts).append(c)
                    if encapsulated and not cur["tag"]:
                        text_parts.append(c)
                continue
        if ch in "\r\n":
            i += 1
            continue
        if not cur["skip"] and (not cur["htmlrtf"] or cur["tag"]):
            (html_parts if encapsulated else text_parts).append(ch)
            if encapsulated and not cur["tag"]:
                text_parts.append(ch)
        i += 1
    html = "".join(html_parts).strip() if encapsulated else None
    return (html or None), "".join(text_parts)


def _html_to_text(html: str) -> str:
    t = re.sub(r"(?is)<(script|style|head)\b.*?</\1>", "", html)
    t = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>|</h[1-6]>|</li>", "\n", t)
    t = re.sub(r"(?s)<[^>]+>", "", t)
    t = _html.unescape(t).replace("\xa0", " ")
    return re.sub(r"\n{3,}", "\n\n", re.sub(r"[ \t]+", " ", t)).strip()


def _text_to_html(text: str) -> str:
    paras = [p for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    return "".join("<p>" + _html.escape(p).replace("\n", "<br>") + "</p>" for p in paras)


def _stream(o, name: str) -> Optional[bytes]:
    return o.openstream(name).read() if o.exists(name) else None


def _prop_str(o, base: str, prefix: str = "") -> str:
    """A string property, Unicode (001F) or 8-bit (001E)."""
    b = _stream(o, f"{prefix}__substg1.0_{base}001F")
    if b is not None:
        return b.decode("utf-16-le", "replace").rstrip("\x00")
    b = _stream(o, f"{prefix}__substg1.0_{base}001E")
    return b.decode("cp1252", "replace").rstrip("\x00") if b is not None else ""


def parse_ole(data: bytes) -> dict[str, Any]:
    try:
        import olefile
    except ImportError as e:                      # pragma: no cover
        raise TemplateFileError("reading Outlook files needs the 'olefile' package") from e
    try:
        o = olefile.OleFileIO(data)
    except Exception as e:  # noqa: BLE001
        raise TemplateFileError("this is not an Outlook template or message") from e
    try:
        subject = _prop_str(o, "0037")
        text = _prop_str(o, "1000")
        html_b = _stream(o, "__substg1.0_10130102") or _stream(o, "__substg1.0_1013001F") or _stream(o, "__substg1.0_1013001E")
        html = html_b.decode("utf-8", "replace") if html_b else None
        if html is not None and html.startswith("\ufeff"):
            html = html[1:]
        if not html:
            rtf_b = _stream(o, "__substg1.0_10090102")
            if rtf_b:
                try:
                    h, t = _rtf_text_and_html(decompress_rtf(rtf_b))
                    html = h or None
                    if not text.strip():
                        text = t.strip()
                except TemplateFileError:
                    pass
        images: list[dict] = []
        for entry in o.listdir(streams=False, storages=True):
            if len(entry) == 1 and entry[0].startswith("__attach_version1.0_#"):
                pre = entry[0] + "/"
                body = _stream(o, pre + "__substg1.0_37010102")
                if not body:
                    continue
                name = _prop_str(o, "3707", pre) or _prop_str(o, "3704", pre) or "attachment"
                cid = _prop_str(o, "3712", pre)
                mime = _prop_str(o, "370E", pre) or _guess_mime(name)
                images.append({"name": name, "cid": cid, "mime": mime, "data": body})
        return {"subject": subject, "text": text, "html": html, "images": images}
    finally:
        o.close()


def _guess_mime(name: str) -> str:
    n = name.lower()
    for ext, m in ((".png", "image/png"), (".jpg", "image/jpeg"), (".jpeg", "image/jpeg"), (".gif", "image/gif"), (".webp", "image/webp"), (".bmp", "image/bmp")):
        if n.endswith(ext):
            return m
    return "application/octet-stream"


def parse_template_file(filename: str, data: bytes) -> dict[str, Any]:
    """{'subject', 'text', 'html', 'images': [{'name','cid','mime','data'}], 'kind'} from an uploaded template file."""
    if not data:
        raise TemplateFileError("the file is empty")
    if len(data) > MAX_BYTES:
        raise TemplateFileError(f"the file is larger than {MAX_BYTES // (1024 * 1024)} MB")
    name = (filename or "").lower()
    if data[:8] == _OLE_MAGIC or name.endswith((".oft", ".msg")):
        got = parse_ole(data)
        kind = "outlook"
    elif name.endswith((".html", ".htm")) or data.lstrip()[:15].lower().startswith((b"<!doctype html", b"<html")):
        raw = data.decode("utf-8", "replace").lstrip("\ufeff")
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", raw)
        got = {"subject": _html.unescape(m.group(1)).strip() if m else "", "text": "", "html": raw, "images": []}
        kind = "html"
    elif name.endswith((".txt", ".text")) or True:
        raw = data.decode("utf-8", "replace").lstrip("\ufeff")
        lines = raw.splitlines()
        subject = ""
        if lines and lines[0].lower().startswith("subject:"):
            subject = lines[0][8:].strip()
            raw = "\n".join(lines[1:]).lstrip("\n")
        got = {"subject": subject, "text": raw, "html": None, "images": []}
        kind = "text"
    html, text = got["html"], got["text"]
    if not html and text:
        html = _text_to_html(text)
    if html and not text.strip():
        text = _html_to_text(html)
    if not (html or text):
        raise TemplateFileError("no message text was found in this file")
    got.update(html=html, text=text, kind=kind)
    return got


def inline_images(html: str, images: list[dict]) -> str:
    """The HTML with each cid: picture replaced by the picture itself (a data: address), for viewing."""
    if not html:
        return html or ""
    by_cid = {i["cid"].strip("<>").lower(): i for i in images if i.get("cid")}

    def sub(m: re.Match) -> str:
        img = by_cid.get(m.group(1).strip("<>").lower())
        if not img:
            return m.group(0)
        return f"data:{img['mime']};base64," + base64.b64encode(img["data"]).decode()

    out = re.sub(r"cid:([^\"'\s)>]+)", sub, html)
    if images and not by_cid:                    # pictures without a content id: show them after the message
        out += "".join(f'<p><img style="max-width:100%" src="data:{i["mime"]};base64,{base64.b64encode(i["data"]).decode()}"></p>'
                       for i in images if i["mime"].startswith("image/"))
    return out


def strip_images(html: str) -> str:
    """The HTML without pictures that are stored as cid: or data: (they would not fit in the template and are kept in the original file)."""
    t = re.sub(r"(?is)<img\b[^>]*\bsrc\s*=\s*[\"'](?:cid:|data:)[^\"']*[\"'][^>]*>", "", html or "")
    return t


def clean_html(html: str, keep_images: bool = False) -> str:
    """The message body only, without Word's scaffolding (comments, conditional blocks, empty o:p tags); pictures are dropped unless keep_images."""
    h = html or ""
    m = re.search(r"(?is)<body\b[^>]*>(.*)</body>", h)
    if m:
        h = m.group(1)
    h = re.sub(r"(?s)<!--.*?-->", "", h)
    h = re.sub(r"(?is)<o:p>\s*</o:p>|</?o:p>", "", h)
    h = re.sub(r"(?is)<(script|style)\b.*?</\1>", "", h)
    if not keep_images:
        h = strip_images(h)
    return re.sub(r"\n{3,}", "\n\n", h).strip()


# ── the pictures of a saved template: kept as files, attached to the e-mail when it is sent ──

IMAGE_CID = "tplimg-{tid}-{k}"
_EXT = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif", "image/webp": "webp", "image/bmp": "bmp"}


def images_folder():
    from pathlib import Path
    from Timesheet import db as tdb
    return Path(tdb.DB_PATH).resolve().parent / "mail-templates"


def store_images(tid: int, html: str, images: list[dict]) -> str:
    """Write the template's pictures next to it and point the HTML at them (cid:tplimg-<id>-<n>), which the mail sender attaches."""
    d = images_folder()
    d.mkdir(parents=True, exist_ok=True)
    out = html or ""
    extra = ""
    for k, img in enumerate((i for i in images if i["mime"].startswith("image/")), start=1):
        (d / f"{int(tid)}-img{k}.{_EXT.get(img['mime'], 'bin')}").write_bytes(img["data"])
        new = IMAGE_CID.format(tid=int(tid), k=k)
        cid = (img.get("cid") or "").strip("<>")
        if cid and re.search(re.escape("cid:" + cid), out, re.I):
            out = re.sub(re.escape("cid:" + cid), "cid:" + new, out, flags=re.I)
        else:
            extra += f'<p><img src="cid:{new}" style="max-width:100%"></p>'
    return out + extra


def find_image(tid: int, k: int):
    d = images_folder()
    return next(iter(sorted(d.glob(f"{int(tid)}-img{int(k)}.*"))), None) if d.is_dir() else None


def delete_images(tid: int) -> None:
    d = images_folder()
    if d.is_dir():
        for f in d.glob(f"{int(tid)}-img*.*"):
            try:
                f.unlink()
            except OSError:
                pass
