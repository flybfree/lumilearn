from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
from html import unescape
from functools import lru_cache
from pathlib import PurePath
import base64
import re
from urllib.parse import unquote

from django.db import connection, transaction
from django.utils.html import escape, strip_tags
from lxml import etree, html

from apps.courses.models import sanitize_text
from apps.quizzes.models import Answer, Question, QuestionAsset, QuestionCategory
from apps.quizzes.response_types import NUMBER, STRUCTURED_TYPES, cloze_parts, matching_parts, option, part


FEEDBACK_REFERENCE = re.compile(r"\b(?:option|answer|choice)\s+['\"(]?[a-z]\b", re.I)
FIXED_ANSWER = re.compile(r"(?:all|none) of the above[.!]?", re.I)
IMAGE_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "image/png"), (b"\xff\xd8\xff", "image/jpeg"),
    (b"GIF87a", "image/gif"), (b"GIF89a", "image/gif"),
)
SUPPORTED_TYPES = {"multichoice", "truefalse", "multianswer", *STRUCTURED_TYPES}
PRECISION = Decimal("0.0000001")


@dataclass
class ParsedAnswer:
    text: str
    fraction: Decimal
    feedback: str
    keep_in_place: bool


@dataclass
class ParsedQuestion:
    category: tuple
    name: str
    text: str
    kind: str
    feedback: str
    mark: Decimal
    penalty: Decimal
    shuffle: bool
    answers: list
    source: str
    response_spec: list = field(default_factory=list)
    cloze_source: str = ""

    @property
    def identity(self):
        return self.source, self.category, self.name, self.text

    @property
    def bank(self):
        return " / ".join(self.category)


@dataclass
class ParsedBank:
    questions: list
    assets: dict
    skipped: list
    warnings: list


class ImportError(ValueError):
    pass


def image_type(data):
    for signature, mime_type in IMAGE_SIGNATURES:
        if data.startswith(signature):
            return mime_type
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def renderable_html(node, bank, label):
    if node is None:
        return ""
    text = node.findtext("text", "")
    if node.get("format") == "plain_text":
        return str(escape(text)).replace("\n", "<br>")
    if "@@PLUGINFILE@@" not in text:
        return sanitize_text(text)

    assets = {}
    for file in node.findall("file"):
        filename = file.get("name", "")
        path = (file.get("path", "/").rstrip("/") + "/" + filename).lstrip("/")
        try:
            if file.get("encoding") != "base64":
                raise ValueError
            data = base64.b64decode("".join((file.text or "").split()), validate=True)
            mime_type = image_type(data)
            if not mime_type or len(data) > 2 * 1024 * 1024:
                raise ValueError
        except ValueError:
            bank.warnings.append((label, f"Skipped unsupported or oversized embedded image {filename}."))
            continue
        digest = sha256(data).hexdigest()
        bank.assets[digest] = (mime_type, data)
        assets[path] = digest

    try:
        fragment = html.fragment_fromstring(text, create_parent=True)
    except (etree.ParserError, ValueError):
        return sanitize_text(text)
    for image in fragment.xpath(".//img[starts-with(@src, '@@PLUGINFILE@@/')]"):
        path = unquote(image.get("src").removeprefix("@@PLUGINFILE@@/"))
        if digest := assets.get(path):
            image.set("src", f"/_quiz_asset/{digest}")
        else:
            bank.warnings.append((label, f"Embedded image unavailable: {path}."))
            image.drop_tree()
    serialized = html.tostring(fragment, encoding="unicode", method="html")
    return sanitize_text(serialized.removeprefix("<div>").removesuffix("</div>"))


def read_decimal(value, low, high, label):
    try:
        decimal = Decimal(value)
        if not decimal.is_finite() or not low <= decimal <= high:
            raise InvalidOperation
        return decimal
    except InvalidOperation as exc:
        raise ValueError(f"Invalid {label}.") from exc


def structured_answers(node, kind, text, bank, label):
    if kind == Question.Type.CLOZE:
        shown, specs = cloze_parts(text)
        return sanitize_text(shown), specs, text
    if kind == Question.Type.MATCHING:
        pairs = [
            (renderable_html(pair, bank, label), pair.findtext("answer/text", "").strip())
            for pair in node.findall("subquestion")
        ]
        if any(not right for _, right in pairs):
            raise ValueError("A matching choice is missing.")
        return text, matching_parts(pairs), ""
    if kind == NUMBER and node.find("units/unit") is not None:
        raise ValueError("Numerical questions that define unit conversions are unsupported.")
    options = []
    for element in node.findall("answer"):
        value = element.findtext("text", "").strip()
        if kind == NUMBER and not value:
            value = (element.text or "").strip()
        fraction = read_decimal(element.get("fraction", "0"), -100, 100, "answer fraction") / 100
        tolerance = element.findtext("tolerance", "0").strip() if kind == NUMBER else "0"
        options.append(option(value, fraction, renderable_html(element.find("feedback"), bank, label), tolerance))
    case_sensitive = node.findtext("usecase", "0").strip().lower() in {"1", "true"}
    return text, [part(kind, options, case_sensitive=case_sensitive)], ""


def parse_question(node, category, bank, source):
    name = node.findtext("name/text", "").strip()
    label = f"{source} · {name or 'Unnamed question'}"
    if not name or len(name) > 200:
        raise ValueError("Enter a question name of 1–200 characters.")
    text = renderable_html(node.find("questiontext"), bank, label)
    if not text.strip():
        raise ValueError("Question text is missing.")
    feedback = renderable_html(node.find("generalfeedback"), bank, label)
    mark = read_decimal(node.findtext("defaultgrade", "1"), 0, Decimal("99999.99"), "default grade")
    penalty = read_decimal(node.findtext("penalty", "0"), 0, 1, "penalty")
    source_kind = node.get("type")
    shuffle = node.findtext("shuffleanswers", "true").strip().lower() not in {"false", "0"}
    if source_kind in STRUCTURED_TYPES or source_kind == "multianswer":
        kind = Question.Type.CLOZE if source_kind == "multianswer" else source_kind
        text, specs, cloze_source = structured_answers(node, kind, text, bank, label)
        return ParsedQuestion(category, name, text, kind, feedback, mark, penalty, shuffle, [], source,
                              specs, cloze_source)
    if source_kind == "truefalse":
        kind = Question.Type.TRUE_FALSE
    elif node.findtext("single", "true").strip().lower() in {"false", "0"}:
        kind = Question.Type.MULTIPLE
    else:
        kind = Question.Type.SINGLE

    answers = []
    for element in node.findall("answer"):
        answer = renderable_html(element, bank, label)
        answer_feedback = renderable_html(element.find("feedback"), bank, label)
        fraction = read_decimal(element.get("fraction", "0"), -100, 100, "answer fraction") / 100
        if not answer.strip():
            raise ValueError("An answer is empty.")
        plain_answer = unescape(strip_tags(answer)).strip()
        answers.append(ParsedAnswer(
            answer, fraction.quantize(PRECISION, rounding=ROUND_HALF_UP), answer_feedback,
            bool(FIXED_ANSWER.fullmatch(plain_answer)),
        ))
    if len(answers) < 2:
        raise ValueError("At least two answers are required.")
    if kind == Question.Type.TRUE_FALSE:
        labels = [unescape(strip_tags(answer.text)).strip().lower() for answer in answers]
        if sorted(labels) != ["false", "true"]:
            raise ValueError("True/false questions must contain both True and False.")
        for answer, label_value in zip(answers, labels):
            answer.text = label_value.title()
        answers.sort(key=lambda answer: answer.text != "True")
    if FEEDBACK_REFERENCE.search(" ".join([strip_tags(feedback), *(strip_tags(answer.feedback) for answer in answers)])):
        bank.warnings.append((label, "Feedback mentions an answer letter, which may change when answers are shuffled."))
    if kind == Question.Type.MULTIPLE:
        positive_total = sum(max(0, answer.fraction) for answer in answers)
        if abs(positive_total - 1) > Decimal("0.0001"):
            bank.warnings.append((label, "Positive answer fractions do not add up to 100%."))
    return ParsedQuestion(category, name, text, kind, feedback, mark, penalty, shuffle, answers, source)


def parse_files(files):
    bank = ParsedBank([], {}, [], [])
    for name, data in files:
        parser = etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True)
        try:
            root = etree.fromstring(data, parser)
        except etree.XMLSyntaxError as exc:
            raise ImportError(f"{name} is not valid XML (line {exc.lineno}).") from exc
        if root.getroottree().docinfo.doctype or root.tag != "quiz":
            raise ImportError(f"{name} must be Moodle XML with a quiz root and no document type declaration.")
        category = ()
        for node in root.findall("question"):
            kind = node.get("type", "")
            if kind == "category":
                components = [part.strip() for part in node.findtext("category/text", "").split("/") if part.strip()]
                if components and re.fullmatch(r"\$[a-z]+\$", components[0], re.I):
                    components = components[1:]
                if len(components) > 30 or any(len(component) > 200 for component in components):
                    raise ImportError(f"{name} exceeds the category limit of 30 levels and 200 characters per name.")
                category = tuple(components)
                continue
            title = node.findtext("name/text", "").strip() or "Unnamed question"
            if kind not in SUPPORTED_TYPES:
                bank.skipped.append((name, title, f"Unsupported type: {kind or 'missing'}."))
                continue
            try:
                bank.questions.append(parse_question(node, category, bank, name))
            except ValueError as exc:
                bank.skipped.append((name, title, str(exc)))
    return bank


def existing_questions(course):
    categories = {
        category.pk: category for category in QuestionCategory.objects.filter(course=course)
    }

    @lru_cache(maxsize=None)
    def imported_path(pk):
        category = categories.get(pk)
        if not category:
            return None
        if category.parent_id is None:
            return (category.import_filename, ()) if category.import_filename else None
        parent = imported_path(category.parent_id)
        if parent:
            return parent[0], (*parent[1], category.name)
        return None

    existing = defaultdict(list)
    for question in Question.objects.filter(course=course).only("name", "text", "category").order_by("pk"):
        path = imported_path(question.category_id)
        if path:
            existing[(*path, question.name, question.text)].append(question)
    return existing


def bank_labels(bank, course):
    roots = list(QuestionCategory.objects.filter(course=course, parent__isnull=True))
    existing = {root.import_filename: root.name for root in roots if root.import_filename}
    used = {root.name.casefold() for root in roots}
    labels = {}
    for source in dict.fromkeys(question.source for question in bank.questions):
        if source in existing:
            labels[source] = existing[source]
            continue
        base = " ".join(PurePath(source).stem.replace("_", " ").split()) or "Question bank"
        label = base[:200]
        number = 2
        while label.casefold() in used:
            suffix = f" ({number})"
            label = base[:200 - len(suffix)] + suffix
            number += 1
        used.add(label.casefold())
        labels[source] = label
    return labels


def preview_rows(bank, course):
    existing = existing_questions(course)
    labels = bank_labels(bank, course)
    seen = set()
    rows = []
    for question in bank.questions:
        duplicate = bool(existing.get(question.identity)) or question.identity in seen
        rows.append((question, labels[question.source], duplicate))
        seen.add(question.identity)
    return rows


def category_for(source, path, cache, course, labels):
    key = (source, path)
    if key not in cache:
        if path:
            parent = category_for(source, path[:-1], cache, course, labels)
            cache[key], _ = QuestionCategory.objects.get_or_create(name=path[-1], parent=parent, course=course)
        else:
            cache[key], _ = QuestionCategory.objects.get_or_create(
                course=course, import_filename=source, defaults={"name": labels[source]},
            )
    return cache[key]


@transaction.atomic
def import_bank(bank, policy, course):
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [int.from_bytes(b"LumiBank", "big")])
    existing = existing_questions(course)
    labels = bank_labels(bank, course)
    categories = {}
    counts = Counter()
    for digest, (mime_type, data) in bank.assets.items():
        QuestionAsset.objects.get_or_create(digest=digest, defaults={"mime_type": mime_type, "data": data})
    for item in bank.questions:
        duplicates = existing[item.identity]
        if duplicates and policy == "skip":
            counts["duplicates_skipped"] += 1
            continue
        category = category_for(item.source, item.category, categories, course, labels)
        if policy == "replace" and duplicates:
            question = Question.objects.select_for_update().get(pk=duplicates[0].pk)
            counts["replaced"] += 1
        else:
            question = Question(name=item.name, category=category, course=course)
            duplicates.append(question)
            counts["imported"] += 1
        question.question_type = item.kind
        question.text = item.text
        question.general_feedback = item.feedback
        question.default_mark = item.mark
        question.penalty = item.penalty
        question.shuffle_answers = item.shuffle
        question.response_spec = item.response_spec
        question.cloze_source = item.cloze_source
        question.save()
        question.answers.all().delete()
        question.answers.bulk_create([
            Answer(question=question, position=position, text=answer.text, fraction=answer.fraction,
                   feedback=answer.feedback, keep_in_place=answer.keep_in_place)
            for position, answer in enumerate(item.answers, start=1)
        ])
    return counts
