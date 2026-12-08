from django import forms

from apps.accounts.models import User

from .models import ContentBlock, Course, Section
from .youtube import parse_video


class CourseForm(forms.ModelForm):
    class Meta:
        model = Course
        fields = ["title", "course_code", "term", "section_code", "is_published"]
        labels = {"course_code": "Course ID", "section_code": "Section ID"}


class CopyCourseForm(forms.Form):
    title = forms.CharField(max_length=200, label="New course title")


class CourseTeachersForm(forms.Form):
    teachers = forms.ModelMultipleChoiceField(
        queryset=User.objects.filter(role=User.Role.TEACHER, is_superuser=False).order_by("name", "email"),
        required=False, widget=forms.CheckboxSelectMultiple,
    )


class SectionForm(forms.ModelForm):
    class Meta:
        model = Section
        fields = ["title", "is_visible"]


class EnrolmentForm(forms.Form):
    student = forms.ModelChoiceField(queryset=User.objects.none())

    def __init__(self, *args, course, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["student"].queryset = User.objects.filter(role=User.Role.STUDENT).exclude(
            enrolled_courses=course,
        ).order_by("name", "email")


BLOCK_FIELDS = {
    ContentBlock.Type.TEXT: ["text"],
    ContentBlock.Type.VIDEO: ["video_id", "start_seconds", "caption"],
    ContentBlock.Type.FILE: ["attachment"],
    ContentBlock.Type.QUIZ: ["quiz", "quiz_heading_level"],
}


class BlockForm(forms.ModelForm):
    video_id = forms.CharField(
        label="YouTube link or video ID", max_length=2048, required=False,
        help_text="Paste a YouTube link or enter the 11-character video ID.",
    )

    class Meta:
        model = ContentBlock
        fields = [
            "is_visible", "text", "video_id", "start_seconds", "caption", "attachment", "quiz", "quiz_heading_level",
        ]
        widgets = {"attachment": forms.FileInput}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in set(self.fields) - {"is_visible", *BLOCK_FIELDS[self.instance.block_type]}:
            del self.fields[field]
        if "quiz" in self.fields:
            field = self.fields["quiz"]
            field.queryset = field.queryset.filter(course_id=self.instance.section.course_id)
            self.fields["quiz_heading_level"].required = False
        if self.instance.block_type == ContentBlock.Type.VIDEO and not self.instance.pk:
            self.initial["start_seconds"] = None

    def clean_quiz_heading_level(self):
        return self.cleaned_data["quiz_heading_level"] or self.instance.quiz_heading_level

    def clean(self):
        cleaned_data = super().clean()
        if "video_id" in cleaned_data:
            video = parse_video(cleaned_data["video_id"])
            if video is None:
                self.add_error("video_id", "Enter a valid YouTube video link or ID.")
            else:
                cleaned_data["video_id"], linked_start = video
                if cleaned_data.get("start_seconds") is None and "start_seconds" not in self.errors:
                    cleaned_data["start_seconds"] = linked_start
        return cleaned_data
