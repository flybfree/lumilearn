#!/usr/bin/env python
"""One-off converter: Moodle backup (.mbz) question bank -> Moodle XML quiz files.

Not part of the app. Used to turn a real course backup into test fixtures and
to migrate a question bank. Reads only `questions.xml` from the archive; nothing
else is extracted. Only multichoice and truefalse are converted. Other types are
counted and reported, not silently dropped.

Usage:
    python -I tools/mbz_questions_to_moodle_xml.py BACKUP.mbz OUT_DIR
"""
import re
import sys
import tarfile
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

SUPPORTED = {"multichoice", "truefalse"}
FORMATS = {"0": "moodle_auto_format", "1": "html", "2": "plain_text", "4": "markdown"}


def cdata(s):
    s = s or ""
    return "<![CDATA[" + s.replace("]]>", "]]]]><![CDATA[>") + "]]>"


def text_el(tag, body, fmt):
    return f'<{tag} format="{FORMATS.get(fmt or "1", "html")}"><text>{cdata(body)}</text></{tag}>'


def category_paths(root):
    cats = {c.findtext("id") or c.get("id"): c for c in root.iter("question_category")}
    cache = {}

    def path(cid):
        if cid in cache:
            return cache[cid]
        c = cats.get(cid)
        if c is None or c.findtext("name") == "top":
            cache[cid] = []
            return []
        cache[cid] = path(c.findtext("parent")) + [(c.findtext("name") or "").strip()]
        return cache[cid]

    return cats, path


def convert_question(q):
    qtype = q.findtext("qtype")
    out = [f'<question type="{qtype}">']
    out.append(f"<name><text>{cdata(q.findtext('name'))}</text></name>")
    out.append(text_el("questiontext", q.findtext("questiontext"), q.findtext("questiontextformat")))
    out.append(text_el("generalfeedback", q.findtext("generalfeedback"), q.findtext("generalfeedbackformat")))
    out.append(f"<defaultgrade>{q.findtext('defaultmark') or '1.0000000'}</defaultgrade>")
    out.append(f"<penalty>{q.findtext('penalty') or '0.0000000'}</penalty>")
    out.append(f"<hidden>{q.findtext('hidden') or '0'}</hidden>")
    if qtype == "multichoice":
        mc = q.find(".//multichoice")
        single = "true" if mc.findtext("single") == "1" else "false"
        shuffle = "true" if mc.findtext("shuffleanswers") == "1" else "false"
        out.append(f"<single>{single}</single><shuffleanswers>{shuffle}</shuffleanswers>")
        out.append(f"<answernumbering>{mc.findtext('answernumbering') or 'abc'}</answernumbering>")
    for a in q.iter("answer"):
        fmt = "html" if qtype == "multichoice" else "moodle_auto_format"
        frac = float(a.findtext("fraction") or 0) * 100
        text = a.findtext("answertext") or ""
        if qtype == "truefalse":
            text = text.strip().lower()
            out.append(f'<answer fraction="{frac:g}"><text>{text}</text>')
        else:
            out.append(f'<answer fraction="{frac:g}" format="{FORMATS.get(a.findtext("answerformat") or "1", fmt)}"><text>{cdata(text)}</text>')
        fb = a.findtext("feedback")
        if fb and fb.strip():
            out.append(text_el("feedback", fb, a.findtext("feedbackformat")))
        else:
            out.append('<feedback format="html"><text></text></feedback>')
        out.append("</answer>")
    out.append("</question>")
    return "\n".join(out)


def safe_name(parts):
    name = "__".join(parts) or "uncategorized"
    return re.sub(r"[^A-Za-z0-9._-]+", "_", name)[:120]


def main(src, out_dir):
    with tarfile.open(src, "r:gz") as t:
        member = t.getmember("questions.xml")
        root = ET.parse(t.extractfile(member)).getroot()
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    cats, path = category_paths(root)
    seen, skipped, written = Counter(), Counter(), 0
    for cid, cat in cats.items():
        parts = path(cid)
        qs = list(cat.iter("question"))
        conv = []
        for q in qs:
            qt = q.findtext("qtype")
            seen[qt] += 1
            if qt in SUPPORTED:
                conv.append(convert_question(q))
            else:
                skipped[qt] += 1
        if not conv:
            continue
        cat_path = "$course$/" + "/".join(parts)
        body = ['<?xml version="1.0" encoding="UTF-8"?>', "<quiz>",
                f'<question type="category"><category><text>{cdata(cat_path)}</text></category></question>']
        body += conv
        body.append("</quiz>")
        (out / f"{safe_name(parts)}.xml").write_text("\n".join(body), encoding="utf-8")
        written += 1
    print(f"files written: {written}")
    print("questions seen:", dict(seen))
    print("skipped (unsupported type):", dict(skipped) or "none")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
