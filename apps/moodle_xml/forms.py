from django import forms


MAX_FILE_BYTES = 8 * 1024 * 1024
MAX_BATCH_BYTES = 32 * 1024 * 1024
MAX_FILES = 60


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class XMLFilesField(forms.FileField):
    widget = MultipleFileInput(attrs={"accept": ".xml,application/xml,text/xml"})

    def clean(self, data, initial=None):
        if not data:
            raise forms.ValidationError("Choose one or more Moodle XML files.")
        if len(data) > MAX_FILES:
            raise forms.ValidationError(f"Choose no more than {MAX_FILES} files per batch.")
        clean_file = super().clean
        files = [clean_file(upload) for upload in data]
        if any(not upload.name.lower().endswith(".xml") for upload in files):
            raise forms.ValidationError("Choose files with the .xml extension.")
        if any(upload.size > MAX_FILE_BYTES for upload in files):
            raise forms.ValidationError("Each XML file must be 8 MiB or less.")
        if sum(upload.size for upload in files) > MAX_BATCH_BYTES:
            raise forms.ValidationError("The combined upload must be 32 MiB or less.")
        return files


class UploadBanksForm(forms.Form):
    files = XMLFilesField(label="Moodle XML files")


class ImportBanksForm(forms.Form):
    duplicates = forms.ChoiceField(
        label="Duplicate questions",
        choices=[
            ("skip", "Skip duplicates"),
            ("copy", "Import all copies"),
            ("replace", "Replace matching questions in the same category"),
        ],
        initial="skip",
        help_text="When replacing, matches in a different category are imported into the category in the file.",
    )
