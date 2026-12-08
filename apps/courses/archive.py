from hashlib import sha256
import json
import logging
from pathlib import PurePosixPath
import re
from shutil import copyfileobj
from tempfile import SpooledTemporaryFile
from zipfile import ZIP_DEFLATED, ZipFile

from django.conf import settings
from django.core.files import File
from django.core.serializers.json import DjangoJSONEncoder
from django.db import transaction
from django.utils.dateparse import parse_datetime

from apps.accounts.models import User
from apps.moodle_xml.importer import image_type
from apps.quizzes.assets import ASSET_SOURCE
from apps.quizzes.engine import validate_response
from apps.quizzes.models import Answer, Attempt, Question, QuestionAsset, QuestionAttempt, QuestionCategory, Quiz, QuizQuestion
from apps.quizzes.response_types import CHOICE, NUMBER, STRUCTURED_TYPES, TEXT, option, part

from .models import ContentBlock, Course, Section, sanitize_text


logger = logging.getLogger(__name__)
COURSE_METADATA = ("course_code", "term", "section_code")
MAX_ARCHIVE = 100 * 1024 * 1024
MAX_EXPANDED = 512 * 1024 * 1024
MAX_MANIFEST = 16 * 1024 * 1024
FIELDS = {
    "categories": ("name", "parent_id", "import_filename"),
    "questions": ("category_id", "name", "question_type", "text", "general_feedback", "shuffle_answers",
                  "default_mark", "penalty", "response_spec", "cloze_source"),
    "answers": ("question_id", "text", "fraction", "feedback", "position", "keep_in_place"),
    "quizzes": ("title", "time_limit_minutes", "attempt_limit", "questions_per_page", "navigation",
                "shuffle_questions", "shuffle_answers", "feedback_mode", "grading_method",
                "pool_category_id", "pool_size", "pool_mark"),
    "quiz_questions": ("quiz_id", "question_id", "position", "mark"),
    "sections": ("parent_id", "title", "is_visible", "position"),
    "blocks": ("section_id", "block_type", "position", "is_visible", "text", "video_id", "start_seconds",
               "caption", "quiz_id", "quiz_heading_level"),
    "attempts": ("quiz_id", "student_id", "number", "status", "started_at", "deadline_at", "submitted_at", "score",
                 "max_score", "shuffle_seed", "questions_per_page", "navigation", "current_page"),
    "results": ("attempt_id", "position", "question_snapshot", "response", "fraction_awarded", "mark_awarded"),
}
CONTENT_GROUPS = tuple(name for name in FIELDS if name not in {"attempts", "results"})


def referenced_assets(value):
    if isinstance(value, str):
        yield from ASSET_SOURCE.findall(value)
    elif isinstance(value, dict):
        for item in value.values():
            yield from referenced_assets(item)
    elif isinstance(value, list):
        for item in value:
            yield from referenced_assets(item)


def backup_course(course_id, include_students=False):
    output = SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        with transaction.atomic(), ZipFile(output, "w", ZIP_DEFLATED) as archive:
            course = Course.objects.select_for_update().get(pk=course_id)
            quizzes = Quiz.objects.select_for_update().filter(course=course).order_by("pk")
            questions = Question.objects.select_for_update().filter(course=course).order_by("pk")
            list(quizzes)
            list(questions)
            sources = {
                "categories": QuestionCategory.objects.filter(course=course),
                "questions": questions,
                "answers": Answer.objects.filter(question__course=course),
                "quizzes": quizzes,
                "quiz_questions": QuizQuestion.objects.filter(quiz__course=course),
                "sections": course.sections.all(),
                "blocks": ContentBlock.objects.filter(section__course=course),
            }
            manifest = {
                "version": 1, "title": course.title,
                **{field: getattr(course, field) for field in COURSE_METADATA},
            }
            if include_students:
                attempts = Attempt.objects.filter(course=course, status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED])
                sources.update(attempts=attempts, results=QuestionAttempt.objects.filter(attempt__in=attempts))
                enrolled = set(course.students.values_list("pk", flat=True))
                ids = enrolled | set(attempts.values_list("student_id", flat=True))
                manifest["students"] = [
                    {"id": user.pk, "name": user.name, "email": user.email, "enrolled": user.pk in enrolled}
                    for user in User.objects.filter(pk__in=ids, role=User.Role.STUDENT)
                ]
            for name, rows in sources.items():
                manifest[name] = list(rows.values("id", *FIELDS[name]))
            assets = list(QuestionAsset.objects.filter(digest__in=set(referenced_assets(manifest))))
            manifest["assets"] = [asset.digest for asset in assets]
            for asset in assets:
                archive.writestr(f"images/{asset.digest}", asset.data)
            for block in sources["blocks"].exclude(attachment=""):
                entry = f"files/{block.pk}/{block.filename}"
                with block.attachment.open("rb") as source, archive.open(entry, "w") as target:
                    copyfileobj(source, target)
            archive.writestr("course.json", json.dumps(manifest, cls=DjangoJSONEncoder))
            validate_zip(archive)
        if output.tell() > MAX_ARCHIVE:
            raise ValueError("This course exceeds the 100 MiB backup size limit.")
        output.seek(0)
        return output
    except Exception:
        output.close()
        raise


def validate_zip(archive):
    members = archive.infolist()
    if len({entry.filename for entry in members}) != len(members):
        raise ValueError("The backup contains duplicate archive entries.")
    if sum(entry.file_size for entry in members) > MAX_EXPANDED:
        raise ValueError("The unpacked course exceeds 512 MiB.")
    if archive.getinfo("course.json").file_size > MAX_MANIFEST:
        raise ValueError("The course manifest is too large.")


def records(manifest, group):
    rows = manifest[group]
    if not isinstance(rows, list):
        raise ValueError("Invalid course records.")
    indexed = {}
    for row in rows:
        if not isinstance(row, dict) or set(row) != {"id", *FIELDS[group]}:
            raise ValueError("Invalid course record fields.")
        key = row["id"]
        if type(key) is not int or key <= 0 or key in indexed:
            raise ValueError("Invalid course record identity.")
        indexed[key] = {key: value for key, value in row.items() if key != "id"}
    return indexed


def validated_specs(kind, specs):
    if not isinstance(specs, list) or len(specs) > 100 or bool(specs) != (kind in STRUCTURED_TYPES):
        raise ValueError("Invalid question response settings.")
    if kind in {NUMBER, TEXT} and len(specs) != 1:
        raise ValueError("Invalid number of question responses.")
    result = []
    for spec in specs:
        spec_kind, weight = spec["kind"], spec["weight"]
        if spec_kind not in {CHOICE, NUMBER, TEXT} or type(weight) is not int or not 1 <= weight <= 9999:
            raise ValueError("Invalid question response type or weight.")
        if (kind in {NUMBER, TEXT} and spec_kind != kind) or (kind == "matching" and spec_kind != CHOICE):
            raise ValueError("Invalid question response type.")
        options = [
            option(item["value"], item["fraction"], item["feedback"], item["tolerance"])
            for item in spec["options"]
        ]
        result.append(part(spec_kind, options, label=sanitize_text(spec["label"]), weight=weight,
                           case_sensitive=bool(spec["case_sensitive"]), shuffle=bool(spec.get("shuffle", True))))
    if kind == "matching" and (len(result) < 2 or len({tuple(x["value"] for x in spec["options"]) for spec in result}) != 1):
        raise ValueError("Invalid matching question choices.")
    return result


def restore_tree(model, rows, course, max_depth):
    copied = {None: None}
    visiting = set()

    def restore_node(key):
        if key in visiting:
            raise ValueError("Invalid category or section hierarchy.")
        if key not in copied:
            visiting.add(key)
            data = dict(rows[key])
            data["parent_id"] = restore_node(data["parent_id"])
            copied[key] = save_record(model, data, course_id=course.pk).pk
            visiting.remove(key)
        return copied[key]

    # A child must not bypass the depth limit when its ancestors were restored first.
    for key, row in rows.items():
        ancestor = row["parent_id"]
        depth = 0
        while ancestor is not None:
            depth += 1
            if depth > max_depth:
                raise ValueError("Invalid category or section hierarchy.")
            ancestor = rows[ancestor]["parent_id"]
        restore_node(key)
    return copied


def save_record(model, data, **overrides):
    row = model(**(data | overrides))
    row.full_clean(validate_unique=False, validate_constraints=False)
    row.save()
    return row


def restore_content(archive, manifest, title, written_files, include_students):
    groups = {name: records(manifest, name) for name in CONTENT_GROUPS}
    metadata = {field: manifest.get(field, "") for field in COURSE_METADATA}
    if not all(isinstance(value, str) for value in metadata.values()):
        raise ValueError("Invalid course metadata.")
    course = save_record(Course, {"title": title, **metadata})
    categories = restore_tree(QuestionCategory, groups["categories"], course, 50)
    sections = restore_tree(Section, groups["sections"], course, 1)
    question_ids = {}
    for key, data in groups["questions"].items():
        question = save_record(
            Question, data, course_id=course.pk, category_id=categories[data["category_id"]],
            response_spec=validated_specs(data["question_type"], data["response_spec"]),
        )
        question_ids[key] = question.pk
    for data in groups["answers"].values():
        save_record(Answer, data, question_id=question_ids[data["question_id"]])
    quiz_ids = {None: None}
    for key, data in groups["quizzes"].items():
        quiz_ids[key] = save_record(Quiz, data, course_id=course.pk, pool_category_id=categories[data["pool_category_id"]]).pk
    for data in groups["quiz_questions"].values():
        save_record(QuizQuestion, data, quiz_id=quiz_ids[data["quiz_id"]], question_id=question_ids[data["question_id"]])

    files_by_block = {}
    for entry in archive.infolist():
        if entry.filename.startswith("files/"):
            pieces = entry.filename.split("/")
            if len(pieces) != 3 or not pieces[1].isascii() or not pieces[1].isdigit():
                raise ValueError("Invalid attachment location.")
            block_id = int(pieces[1])
            filename = pieces[2]
            if block_id in files_by_block or block_id not in groups["blocks"] or not filename or "\\" in filename:
                raise ValueError("Invalid attachment reference.")
            if filename in {".", ".."} or entry.file_size > settings.COURSE_UPLOAD_MAX_BYTES:
                raise ValueError("An attachment is invalid or exceeds the course upload limit.")
            files_by_block[block_id] = entry
    for key, data in groups["blocks"].items():
        block = ContentBlock(**(data | {"section_id": sections[data["section_id"]], "quiz_id": quiz_ids[data["quiz_id"]]}))
        entry = files_by_block.get(key)
        if entry:
            if block.block_type != ContentBlock.Type.FILE:
                raise ValueError("An attachment references a non-file content block.")
            with archive.open(entry) as source:
                upload = File(source, name=PurePosixPath(entry.filename).name)
                upload.size = entry.file_size
                block.attachment = upload
                block.full_clean(validate_unique=False, validate_constraints=False)
                block.attachment.save(upload.name, upload, save=False)
                written_files.append((block.attachment.storage, block.attachment.name))
        else:
            block.full_clean(validate_unique=False, validate_constraints=False)
        block.save()

    if not isinstance(manifest["assets"], list):
        raise ValueError("Invalid image references.")
    content_assets = set(referenced_assets(groups)) if not include_students else None
    for digest in manifest["assets"]:
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("Invalid image reference.")
        if content_assets is not None and digest not in content_assets:
            continue
        info = archive.getinfo(f"images/{digest}")
        if info.file_size > 2 * 1024 * 1024:
            raise ValueError("An embedded image exceeds the size limit.")
        contents = archive.read(info)
        kind = image_type(contents)
        if not kind or sha256(contents).hexdigest() != digest:
            raise ValueError("An embedded image is invalid.")
        QuestionAsset.objects.get_or_create(digest=digest, defaults={"mime_type": kind, "data": contents})
    if include_students and "students" in manifest:
        restore_results(manifest, course, quiz_ids)
    return course


def clean_snapshot(snapshot):
    if not isinstance(snapshot, dict) or snapshot["type"] not in Question.Type.values:
        raise ValueError("Invalid question snapshot.")
    if not isinstance(snapshot["mark"], str):
        raise ValueError("Invalid question mark in snapshot.")
    snapshot["text"] = sanitize_text(snapshot["text"])
    snapshot["general_feedback"] = sanitize_text(snapshot["general_feedback"])
    if snapshot["type"] in STRUCTURED_TYPES:
        specs = validated_specs(snapshot["type"], snapshot["parts"])
        for original, cleaned in zip(snapshot["parts"], specs):
            for old, new in zip(original["options"], cleaned["options"]):
                new["id"] = old["id"]
        snapshot["parts"] = specs
    else:
        for answer in snapshot["answers"]:
            answer["text"] = sanitize_text(answer["text"])
            answer["feedback"] = sanitize_text(answer["feedback"])
    return snapshot


def restore_results(manifest, course, quiz_ids):
    students = {}
    for row in manifest["students"]:
        email = User.objects.normalize_email(row["email"])
        user = User.objects.filter(email=email).first()
        if user is None:
            user = User(email=email, name=row["name"], role=User.Role.STUDENT)
            user.set_unusable_password()
            user.full_clean(validate_unique=False, validate_constraints=False)
            user.save()
        elif user.role != User.Role.STUDENT or user.is_superuser:
            raise ValueError("A student email in this backup belongs to a teacher or administrator.")
        if row["id"] in students:
            raise ValueError("The backup contains a repeated student record.")
        students[row["id"]] = user.pk
        if row["enrolled"]:
            course.students.add(user)
    attempts = {}
    for key, data in records(manifest, "attempts").items():
        if data["status"] not in {Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED}:
            raise ValueError("Only completed quiz attempts can be restored.")
        for field in ("started_at", "deadline_at", "submitted_at"):
            if data[field] is not None:
                data[field] = parse_datetime(data[field])
        attempts[key] = save_record(
            Attempt, data, course_id=course.pk, quiz_id=quiz_ids[data["quiz_id"]],
            student_id=students[data["student_id"]],
        ).pk
    for data in records(manifest, "results").values():
        snapshot = clean_snapshot(data["question_snapshot"])
        response = data["response"]
        if not isinstance(response, list) or any(not isinstance(value, str) for value in response):
            raise ValueError("Invalid saved answers.")
        if response:
            validate_response(snapshot, response)
        save_record(QuestionAttempt, data, attempt_id=attempts[data["attempt_id"]], question_snapshot=snapshot)


def restore_course(upload, title, include_students=False):
    written_files = []
    try:
        with ZipFile(upload) as archive:
            validate_zip(archive)
            manifest = json.loads(archive.read("course.json"))
            if not isinstance(manifest, dict) or manifest.get("version") != 1:
                raise ValueError("Choose an exported LumiLearn course backup.")
            with transaction.atomic():
                return restore_content(archive, manifest, title or manifest["title"], written_files, include_students)
    except Exception:
        for storage, name in written_files:
            try:
                storage.delete(name)
            except OSError:
                logger.exception("Could not remove an attachment from a failed course restore.")
        raise
