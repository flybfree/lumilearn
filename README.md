# LumiLearn

## Local setup

Create and activate a Python 3.13 virtual environment, then run:

```sh
python -m pip install -r requirements-dev.txt
python manage.py migrate
python manage.py bootstrap_admin
python manage.py runserver
```

Open http://localhost:8000 and sign in as `admin@lumilearn.test` with the initial
password `lumilearn`. Change the password at the first sign-in. Use this bootstrap
command on a private local instance.

Administrators can invite teachers under **Teachers**, then select **Assign
teachers** on a course. Teachers can edit the courses they are assigned to. The
**Students** page sends student invitations. In development Django prints
invitation emails to the server console.

From a course's **Enrolments** page, use **Invite student by link** or upload a
UTF-8 CSV under **Import CSV roster**. Include the columns `name,email`.
Existing student accounts are matched by email. Share pending students'
invitation links privately so they can set their own passwords.

Run the tests with `python -m pytest`.

Teachers can create a course from the Courses dashboard, add sections and content, and
assign students under Enrolments. Students see the course once it is published and their
account is active. Teachers can reorder sections and blocks with drag handles or the
move buttons, then save each list's order.

From Courses, choose **Import lesson plan** to preview a Word `.docx` and create a
draft course. The importer creates one section per day, with subsections for
Objectives, Lecture Topics, Textbook Readings, and Assignments.

Use **Back up course** on a course page to download course content and files.
Administrators can use **Restore course** to create a separate draft from the ZIP.
Check **Include students and completed quiz results** when exporting and again
when restoring to carry over the student roster and results. Restored students are
matched by email. New student accounts can be activated through a student invitation.

From a course, open **Quizzes and question banks**. Choose **Import question banks** to preview and import Moodle XML into that course. Each distinct filename identifies a bank and preserves its Moodle categories underneath. Duplicate checks stay within the same bank and topic. You can also
create questions by hand. In **New quiz**, filter by bank, select questions, and
click **Add selected questions**. After saving, add the quiz to a course section
with **Add quiz**. Quiz attempts are counted separately for each course. Timed
attempts are graded when next opened after expiry. To finalize overdue attempts
without waiting for a visit, run `python manage.py expire_quiz_attempts`.

Use **Random draw bank** and **Questions to draw** to sample questions from a bank
and its subcategories. A quiz can combine fixed questions with a draw. Each attempt
keeps its original draw even if the bank is edited.

New questions can use short answers with wildcards, numbers with tolerances,
matching pairs, or Moodle Cloze blanks. Moodle XML imports support these question
types as well. Numerical questions with Moodle unit conversions are reported in
the import preview.

## Docker Compose

Copy `.env.example` to `.env` and set the public HTTPS hostname, Django secret key, database password, and SMTP settings. Point DNS at the VPS and make ports 80 and 443 available to Caddy.

```sh
docker compose up -d --build
docker compose exec web python manage.py createsuperuser
```

The web service applies migrations and collects static files on startup. Postgres, uploaded media, and Caddy certificate data use named volumes.
Sign-in is throttled: five failed attempts lock that email address for 15 minutes
(`LOGIN_MAX_FAILURES`, `LOGIN_LOCKOUT_SECONDS`). The counter is held in memory by the
single gunicorn worker, so configure a shared cache before adding workers.

The attachment limit defaults to 100 MiB. Set `COURSE_UPLOAD_MAX_BYTES` to change it
and leave room for multipart form overhead in Caddy's `COURSE_REQUEST_MAX_BYTES`.
