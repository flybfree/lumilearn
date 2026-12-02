import csv
from decimal import Decimal
from io import StringIO

from django import forms
from django.forms import BaseInlineFormSet, inlineformset_factory

from apps.courses.models import sanitize_text

from .models import Answer, Question, QuestionCategory, Quiz, QuizQuestion
from .response_types import NUMBER, STRUCTURED_TYPES, TEXT, cloze_parts, matching_parts, option, part


class QuestionForm(forms.ModelForm):
    answer_key = forms.CharField(label="Answer key", required=False, widget=forms.Textarea(attrs={"rows": 6}))
    case_sensitive = forms.BooleanField(required=False, label="Require matching capitalization for short answers")
    correct_boolean = forms.ChoiceField(
        choices=[("", "Choose an answer"), ("true", "True"), ("false", "False")],
        required=False, label="Correct answer for true/false",
    )

    class Meta:
        model = Question
        fields = ["category", "name", "question_type", "text", "general_feedback", "shuffle_answers"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["category"].queryset = QuestionCategory.objects.filter(course_id=self.instance.course_id)
        if self.instance.pk and self.instance.question_type == Question.Type.TRUE_FALSE:
            correct = self.instance.answers.filter(fraction=1).first()
            if correct:
                self.initial["correct_boolean"] = correct.text.lower()
        if self.instance.question_type == Question.Type.CLOZE:
            self.initial["text"] = self.instance.cloze_source
        elif self.instance.response_spec:
            self.initial.update(self.initial_answer_key())

    def initial_answer_key(self):
        specs = self.instance.response_spec
        kind = self.instance.question_type
        output = StringIO()
        writer = csv.writer(output, delimiter="|", lineterminator="\n")
        if kind == Question.Type.MATCHING:
            correct = set()
            for spec in specs:
                answer = next(item["value"] for item in spec["options"] if item["fraction"] == "1")
                writer.writerow([spec["label"], answer])
                correct.add(answer)
            for item in specs[0]["options"]:
                if item["value"] not in correct:
                    writer.writerow(["", item["value"]])
        else:
            for item in specs[0]["options"]:
                columns = [item["value"]]
                if kind == NUMBER:
                    columns.append(item["tolerance"])
                writer.writerow([*columns, item["fraction"], item["feedback"]])
        return {"answer_key": output.getvalue(), "case_sensitive": specs[0]["case_sensitive"]}

    def clean_text(self):
        text = self.cleaned_data["text"]
        if self.cleaned_data.get("question_type") != Question.Type.CLOZE:
            text = sanitize_text(text)
        if not text.strip():
            raise forms.ValidationError("Enter question text.")
        return text

    def clean(self):
        data = super().clean()
        if data.get("question_type") == Question.Type.TRUE_FALSE and not data.get("correct_boolean"):
            self.add_error("correct_boolean", "Choose True or False.")
        kind = data.get("question_type")
        self.instance.response_spec = []
        self.instance.cloze_source = ""
        if kind == Question.Type.CLOZE and "text" in data:
            try:
                self.instance.cloze_source = data["text"]
                text, self.instance.response_spec = cloze_parts(data["text"])
                data["text"] = sanitize_text(text)
            except ValueError as error:
                self.add_error("text", str(error))
        elif kind in STRUCTURED_TYPES and kind != Question.Type.CLOZE:
            try:
                self.instance.response_spec = self.parse_answer_key(kind, data)
            except (ValueError, csv.Error) as error:
                self.add_error("answer_key", str(error))
        return data

    def parse_answer_key(self, kind, data):
        rows = [[column.strip() for column in row] for row in csv.reader(
            StringIO(data.get("answer_key", "")), delimiter="|", skipinitialspace=True, strict=True,
        ) if any(column.strip() for column in row)]
        if len(rows) > 100:
            raise ValueError("Enter no more than 100 answer rows.")
        if kind == Question.Type.MATCHING:
            if any(len(row) != 2 or not row[1] for row in rows):
                raise ValueError("Enter each pair as prompt | matching answer.")
            return matching_parts([(sanitize_text(left), right) for left, right in rows])
        options = []
        columns = 4 if kind == NUMBER else 3
        for row in rows:
            if len(row) > columns:
                raise ValueError("Too many columns in an answer row.")
            values = row + [""] * (columns - len(row))
            if kind == NUMBER:
                value, tolerance, credit, feedback = values
            else:
                value, credit, feedback = values
                tolerance = "0"
            options.append(option(value, credit or "1", feedback, tolerance or "0"))
        return [part(kind, options, case_sensitive=data.get("case_sensitive", False))]


class AnswerForm(forms.ModelForm):
    class Meta:
        model = Answer
        fields = ["text", "fraction", "feedback", "keep_in_place"]
        widgets = {"text": forms.Textarea(attrs={"rows": 2}), "feedback": forms.Textarea(attrs={"rows": 2})}

    def clean_text(self):
        text = sanitize_text(self.cleaned_data["text"])
        if not text.strip():
            raise forms.ValidationError("Enter answer text.")
        return text


class AnswerFormSet(BaseInlineFormSet):
    question_type = None

    def clean(self):
        super().clean()
        if any(self.errors):
            return
        answers = [
            form.cleaned_data for form in self.forms if form.cleaned_data and not self._should_delete_form(form)
        ]
        if len(answers) < 2:
            raise forms.ValidationError("Add at least two answers.")
        fractions = [answer["fraction"] for answer in answers]
        if self.question_type == Question.Type.SINGLE and fractions.count(Decimal(1)) != 1:
            raise forms.ValidationError("Set exactly one answer to full credit (1).")
        if self.question_type == Question.Type.MULTIPLE and sum(max(0, fraction) for fraction in fractions) != 1:
            raise forms.ValidationError("Positive fractions must add up to 1.")

    def save(self, commit=True):
        saved = super().save(commit=commit)
        if commit:
            for index, form in enumerate(self.forms, start=1):
                if form.cleaned_data and not self._should_delete_form(form):
                    Answer.objects.filter(pk=form.instance.pk).update(position=index)
        return saved


AnswerForms = inlineformset_factory(
    Question, Answer, form=AnswerForm, formset=AnswerFormSet, extra=4, max_num=100, validate_max=True,
)


class QuizForm(forms.ModelForm):
    class Meta:
        model = Quiz
        fields = [
            "title", "time_limit_minutes", "attempt_limit", "questions_per_page", "navigation",
            "shuffle_questions", "shuffle_answers", "feedback_mode", "grading_method",
            "pool_category", "pool_size", "pool_mark",
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["pool_category"].queryset = QuestionCategory.objects.filter(course_id=self.instance.course_id)
        self.fields["pool_category"].label = "Random draw bank"
        self.fields["pool_category"].help_text = "Includes questions in subcategories."
        self.fields["pool_size"].label = "Questions to draw"
        self.fields["pool_size"].help_text = "Use 0 to disable the random draw."
        self.fields["pool_mark"].label = "Points per drawn question"
        self.fields["pool_size"].required = False
        self.fields["pool_mark"].required = False

    def clean(self):
        data = super().clean()
        if data.get("attempt_limit") == 0 and data.get("feedback_mode") == Quiz.Feedback.LAST:
            self.add_error("feedback_mode", "Set an attempt limit to release feedback after the last attempt.")
        if "pool_size" in data:
            data["pool_size"] = data["pool_size"] or 0
            if data["pool_size"] and not data.get("pool_category"):
                self.add_error("pool_category", "Choose a question bank for the random draw.")
        if "pool_mark" in data and data["pool_mark"] is None:
            data["pool_mark"] = Decimal(1)
        return data


class QuizQuestionForm(forms.ModelForm):
    class Meta:
        model = QuizQuestion
        fields = ["question", "position", "mark"]
        widgets = {"question": forms.HiddenInput}

    def __init__(self, *args, course_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["question"].queryset = Question.objects.filter(course_id=course_id)

    @property
    def question_caption(self):
        question = getattr(self, "cleaned_data", {}).get("question")
        if question:
            return question.name
        return self.instance.question.name if self.instance.question_id else ""


class QuizQuestionFormSet(BaseInlineFormSet):
    def get_form_kwargs(self, index):
        return {**super().get_form_kwargs(index), "course_id": self.instance.course_id}

QuizQuestionForms = inlineformset_factory(
    Quiz, QuizQuestion, form=QuizQuestionForm, formset=QuizQuestionFormSet, extra=0,
    max_num=200, validate_max=True,
)


class CategoryForm(forms.ModelForm):
    class Meta:
        model = QuestionCategory
        fields = ["name", "parent"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["parent"].queryset = QuestionCategory.objects.filter(course_id=self.instance.course_id)
