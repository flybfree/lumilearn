# LumiLearn: Plan

A small, self-hosted, single-tenant learning platform. Course pages and a quiz engine are the core, with Moodle XML import for questions.

## Status (updated 2026-12-02)
Phases 1 to 5 are built and the 32 tests pass. Phase 6 and the items in "Open items" remain. Not verified yet: a Docker deployment run, a browser walk-through, and a review of every view's permission checks.

## Scope
- **In**: courses with rich-text pages, YouTube videos and file attachments; quiz engine with auto-grading; Moodle XML import; teacher and student roles.
- **Out**: gradebook, messaging, manual grading (no essay type), Moodle XML export, self-registration, multi-tenancy, forums, direct import of `.mbz` backups.
- **Added during the build** (not in the original plan):
  - Administrator role: bootstrap admin with forced password change, administrators invite teachers and assign them to courses.
  - Student onboarding: roster CSV import and shareable invitation links.
  - Course tools: backup and restore as ZIP (optionally with the roster and quiz results), course copy, student preview.
  - Lesson plan import: a Word `.docx` becomes a draft course, one section per day with subsections.
  - Nested sections, quiz heading levels, and a question bank per imported filename, scoped to a course.
  - `expire_quiz_attempts` management command, an administrator manual (`.docx`), and private-network deployment docs.

## Stack
- Python, Django, HTMX, plain JavaScript (Alpine.js was dropped, not needed)
- SQLite for dev, Postgres for deployment
- Docker Compose on a VPS: gunicorn, Postgres, Caddy (HTTPS), media volume
- `lxml` for XML parsing, `nh3` for HTML sanitizing, pytest-django for tests
- No Celery. Scheduled work is done with management commands.

## Accounts and enrolment
- Teachers create accounts (name and email). The student gets an email invite with a one-time link, sets a password, and is thereby email-verified and enrolled.
- Unverified accounts cannot log in.
- Roles: teacher and student only. SMTP settings come from env vars, and the console backend is used in dev.

## Course content
```
Course -> Section (ordered) -> ContentBlock (ordered)
block_type: text | video | file | quiz
```
- One `ContentBlock` table with per-type validation in `clean()` and a renderer registry.
- `text`: HTML from a rich-text editor, sanitized with `nh3` on save.
- `video`: YouTube video ID, optional start time and caption. The server renders `youtube-nocookie.com/embed/<id>`. Raw iframes are never accepted.
- `file`: uploaded file, served through a permission-checked view (never raw public URLs). Real course files are mostly PowerPoint (16) and PDFs, so a modest upload limit (default 100 MB, configurable in Django and Caddy, with a clear error when exceeded) is enough. Large software installers are not hosted.
- `quiz`: FK to a Quiz.
- Draft support: `is_published` on the course, `is_visible` on sections and blocks.
- Backup is `pg_dump` plus the media volume.

## Quiz engine
Principle: snapshot at attempt time, grade on the server, store everything needed to re-display the result.

```
QuestionCategory (nested) -> Question -> Answer (fraction -1..1, feedback, position, keep_in_place)
Quiz -> QuizQuestion (position, mark)
Attempt (status, started_at, deadline_at, submitted_at, score, max_score, shuffle_seed)
  -> QuestionAttempt (position, question_snapshot JSON, response JSON, fraction_awarded, mark_awarded)
```

### Attempt flow
1. Start: check enrolment and attempts remaining, create the Attempt, pick and shuffle questions, create a QuestionAttempt with a snapshot for each.
2. Answer: HTMX autosave to `response`. The server rejects saves after `deadline_at`. The client timer is cosmetic.
3. Submit or expire: grade in one transaction. Expired attempts are finalized lazily or by a management command.
4. Grading uses only snapshot and response, never the live Question. Each type has a pure `grade(snapshot, response)`.
5. Correct-answer data is never sent to the browser during an attempt, and responses are validated against the snapshot.

### Shuffling (per student)
- Shuffled once at attempt start and stored, so reloads and review show the same order. Each new attempt gets a fresh shuffle.
- Settings: quiz `shuffle_questions`. Question `shuffle_answers` (from XML), with a quiz-level override of use question setting, always, or never.
- Seed comes from `secrets` and is saved on the Attempt for debugging. The snapshot remains the source of truth.
- Not shuffled: true/false (True first). Answers flagged `keep_in_place`, which the importer auto-detects for "All of the above" and "None of the above". For matching and cloze, only the right-hand choices shuffle.
- Display letters are assigned after shuffling. The import preview warns about feedback that mentions "option b" and similar.

### Results
- Student: review page rendered from the stored snapshot, response and awarded marks, governed by the quiz `feedback_mode` (none, score only, full review, after last attempt). Shows each attempt's score and the best.
- Teacher: per-quiz attempts table (student, attempt number, score, time taken, date), CSV export, open any attempt's review, delete an attempt to allow a retry.
- Per-quiz setting for whether best or latest attempt counts.

## Moodle XML import
- Parse with `lxml`. Sanitize HTML with `nh3`. Decode base64 `<file>` images into stored Assets.
- Handle `<question type="category">` as nested categories.
- Preview before commit: shows what will be created, what is skipped (essay, description) and warnings.
- Preserve `fraction`, per-answer feedback, general feedback, `single`, `shuffleanswers` and default grade. `penalty` is stored but ignored.
- Detect likely duplicates on import (same name and question text). The real course has the same question in several categories, for example "BCP Purpose" in Chapter 15 and Chapter 17. Preview offers skip, import anyway, or replace.
- Category paths look like `$course$/Parent/Child` and become nested QuestionCategory rows.
- Multichoice with `single=false` is multiple-answer. Fractions are positive and sum to 100, and scoring is the sum of selected fractions, clamped to 0..1. Negative fractions are supported but unused in the real data.
- Test data:
  - `SampleQuestions/`: Chapter 1 MC (30) and TF (30), simple cases.
  - `reference/converted_xml/`: 41 files and 1,370 real questions (1,175 multichoice, 195 truefalse, 164 of them multiple-answer), made from the course backup by `tools/mbz_questions_to_moodle_xml.py`. The importer must load all of them without errors.
  - Still needed as generated fixtures: images (base64 `<file>`), cloze, matching, numerical, shortanswer, negative fractions.

## Reference: the sample course backup
`reference/` holds a Moodle backup (IT243, no user data). Findings that shaped this plan:
- 16 sections ("Day 1" to "Day 12" and unnamed ones) holding 22 files, 17 quizzes, 9 text labels and 1 forum. This maps onto the section and block model. Forums are out of scope.
- 1,370 questions in 81 categories, only multichoice and truefalse. 164 are multiple-answer. No images, tables or code in the questions, but plenty of inline `style=` attributes, which is a good sanitizer test.
- 240 of 1,175 multichoice questions have shuffle off, so the per-question flag must be honoured.
- Quiz settings in use: time limit, attempts, shuffle answers, questions per page (10), free navigation, grading method. Questions-per-page and navigation (free or sequential) should be quiz settings.
- Importing `.mbz` files directly stays out of scope. The converter script in `tools/` is a one-off and not part of the app. It reads only `questions.xml` and extracts nothing else.

## Phases
Status: phases 1 to 5 built. Phase 6 in progress.

1. **Foundation**: scaffold, Docker Compose with Caddy, custom user model, invite and verify flow, roles, CI.
2. **Courses**: course, section and block CRUD, rich text, YouTube blocks, file attachments, enrolment, student dashboard, drag-and-drop ordering.
3. **Quiz core**: models, multichoice (single and multiple-answer) and truefalse, quiz builder, questions per page and navigation settings, attempt flow with shuffling, autosave, grading, results and teacher attempts table.
4. **Moodle XML import**: importer with preview and duplicate detection, tested on the sample files and all 41 converted real files, plus generated fixtures.
5. **More types and options** (built; not used by the real course): shortanswer, numerical, matching, cloze, and **optional question pools** (a quiz draws N random questions from a category per student).
6. **Hardening** (in progress): permission review, accessibility, Docker deployment test on a VPS, and a full-instance backup routine.

## Project layout
```
lumilearn/
  config/
  apps/
    accounts/  courses/  quizzes/  moodle_xml/
  templates/  static/  tests/
  SampleQuestions/        # Moodle XML samples
  reference/              # sample course backup and converted_xml/ (test data, not shipped)
  tools/                  # one-off scripts, e.g. mbz_questions_to_moodle_xml.py
  docker-compose.yml  Caddyfile  PLAN.md
```

## Open items
- Permission review done 2026-12-02: access checks hold, and `tests/test_permissions.py` locks them in. Sign-in is throttled per email. Still open: the bootstrap admin uses a fixed public password until first sign-in, and `/admin/` is publicly reachable.
- Keyboard navigation: the shared page layout has a skip link that moves keyboard focus to the main content. Verified in Chrome.
- Local Docker Compose smoke tests cover HTTPS startup, the login page, and static files. A VPS deployment and full-instance recovery rehearsal remain open.
- Later idea: a class storage folder for file sharing (large files, software), possibly after phase 6.
- The sample backup has no images or cloze, so those need generated fixtures.
- Vimeo or file-upload video is assumed out of scope.
