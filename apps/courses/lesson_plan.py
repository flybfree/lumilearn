from html import escape
import re
from zipfile import BadZipFile, ZipFile

from django.db import transaction
from lxml import etree

from .models import ContentBlock, Course, Section


SUBSECTIONS = ("Objectives", "Lecture Topics", "Textbook Readings", "Assignments")
LABELS = {label.casefold(): label for label in SUBSECTIONS}
LABELS.update({"objective": "Objectives", "lecture topic": "Lecture Topics",
               "textbook reading": "Textbook Readings", "assignment": "Assignments"})
OTHER_HEADING = re.compile(
    r"^(?:Instructor Preparation|Textbook|Phase \d+|Week \d+)(?:\s*[:–—-]|$)",
    re.IGNORECASE,
)
PERIOD = re.compile(
    r"^(?:Daily Lesson Plan\s*[:–—-]\s*)?(Day|Lesson)\s+(\d{1,4})(?:\s*[:–—-]\s*(\S.*))?$",
    re.IGNORECASE,
)
LAB_LABELS = {"lab", "labs", "lab(s)"}
MATERIALS_LABELS = {
    "student materials required", "student preparation and materials required",
    "student preparation and required materials", "student preparation",
}
READING = re.compile(r"^(?:read(?:ing)?\s+(?:selections?\s+)?from\s+.+?|assigned reading)\s*:", re.IGNORECASE)
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MAX_XML_BYTES = 16 * 1024 * 1024


def paragraphs(upload):
    try:
        with ZipFile(upload) as archive:
            info = archive.getinfo("word/document.xml")
            if info.file_size > MAX_XML_BYTES:
                raise ValueError("The Word document contains too much text to preview.")
            xml = archive.read(info)
        root = etree.fromstring(xml, etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
    except (BadZipFile, KeyError, etree.XMLSyntaxError, NotImplementedError, RuntimeError) as error:
        raise ValueError("Choose a valid Word .docx lesson plan.") from error
    body = root.find(f"{W}body")
    if body is None or root.getroottree().docinfo.doctype:
        raise ValueError("Choose a valid Word .docx lesson plan.")
    for paragraph in body.iter(f"{W}p"):
        props = paragraph.find(f"{W}pPr")
        is_list = False
        if props is not None:
            style = props.find(f"{W}pStyle")
            is_list = props.find(f"{W}numPr") is not None or (
                style is not None and style.get(f"{W}val", "").startswith(("ListParagraph", "ListBullet", "ListNumber"))
            )
        text = "".join(
            node.text or "" if node.tag == f"{W}t" else "\n" if node.tag in {f"{W}br", f"{W}cr"} else " "
            for node in paragraph.iter() if node.tag in {f"{W}t", f"{W}br", f"{W}cr", f"{W}tab"}
        )
        for line in text.splitlines():
            if line.strip():
                yield line.strip(), is_list


def parse_lesson_plan(upload):
    days = {}
    repeats = set()
    current = None
    active = None
    area = None
    for line, is_list in paragraphs(upload):
        if heading := PERIOD.fullmatch(line):
            kind, identifier, topic = heading.groups()
            number = int(identifier)
            if area == "labs" and current is not None and (kind.casefold(), number) == current_key:
                continue
            current_key = (kind.casefold(), number)
            title = f"{kind.title()} {number}" + (f" · {topic}" if topic else "")
            if len(title) > 200:
                raise ValueError("Keep each day or lesson heading to 200 characters or fewer.")
            if current_key in days:
                repeats.add(number)
            current = days.setdefault(current_key, {"title": title, "groups": {label: [] for label in SUBSECTIONS}})
            active = None
            area = None
            continue
        if current is None:
            continue
        label, separator, rest = line.partition(":")
        label = label.strip().casefold()
        subsection = LABELS.get(label)
        if subsection and (not is_list or active is None):
            active = subsection
            area = None
            line = rest.lstrip(" :") if separator else ""
        elif not is_list and label in LAB_LABELS | MATERIALS_LABELS:
            active = None
            area = "materials" if label in MATERIALS_LABELS else "labs"
        elif area == "materials":
            if READING.match(line):
                entry = {"text": line, "bullet": is_list}
                readings = current["groups"]["Textbook Readings"]
                if entry not in readings:
                    readings.append(entry)
            continue
        elif not is_list and OTHER_HEADING.match(line):
            active = None
            area = None
        if active and line:
            entry = {"text": line, "bullet": is_list}
            entries = current["groups"][active]
            if entry not in entries:
                entries.append(entry)
    if not days:
        raise ValueError("No day or lesson headings found. Use headings such as Day 1 or Lesson 1.")
    return list(days.values()), sorted(repeats)


def group_html(entries):
    blocks = []
    bullets = []
    for entry in entries:
        text = escape(entry["text"])
        if entry["bullet"]:
            bullets.append(f"<li>{text}</li>")
        else:
            if bullets:
                blocks.append(f"<ul>{''.join(bullets)}</ul>")
                bullets.clear()
            blocks.append(f"<p>{text}</p>")
    if bullets:
        blocks.append(f"<ul>{''.join(bullets)}</ul>")
    return "".join(blocks)


@transaction.atomic
def create_course_from_plan(title, days):
    course = Course.objects.create(title=title)
    for position, day in enumerate(days, start=1):
        parent = Section.objects.create(course=course, title=day["title"], position=position)
        for order, label in enumerate(SUBSECTIONS, start=1):
            section = Section.objects.create(course=course, parent=parent, title=label, position=order)
            entries = day["groups"][label]
            if entries:
                ContentBlock.objects.create(
                    section=section, block_type=ContentBlock.Type.TEXT, position=1, text=group_html(entries),
                )
    return course
