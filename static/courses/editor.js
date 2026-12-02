const source = document.querySelector("#id_text");
const initial = document.querySelector("#editor-initial-html");
if (source && initial) {
    const editor = document.createElement("div");
    editor.id = "rich-text";
    editor.contentEditable = "true";
    editor.setAttribute("role", "textbox");
    editor.setAttribute("aria-label", "Text");
    editor.setAttribute("aria-multiline", "true");
    editor.style.cssText = "border: 1px solid; min-height: 8rem; padding: .5rem; max-width: 45rem";
    editor.innerHTML = JSON.parse(initial.textContent);

    const toolbar = document.createElement("div");
    const styleLabel = document.createElement("label");
    styleLabel.textContent = "Text style ";
    const styles = document.createElement("select");
    for (const [value, label] of [
        ["", "Choose a style"], ["p", "Body text"], ["h3", "Outline level 1"],
        ["h4", "Outline level 2"], ["h5", "Outline level 3"], ["h6", "Outline level 4"],
    ]) {
        styles.add(new Option(label, value));
    }
    styles.options[0].disabled = true;
    styleLabel.append(styles);
    toolbar.append(styleLabel);

    let editorRange = null;
    document.addEventListener("selectionchange", () => {
        const selection = window.getSelection();
        if (selection.rangeCount && editor.contains(selection.anchorNode) && editor.contains(selection.focusNode)) {
            editorRange = selection.getRangeAt(0).cloneRange();
        }
    });
    styles.addEventListener("change", () => {
        const range = editorRange;
        editor.focus();
        if (range && editor.contains(range.commonAncestorContainer)) {
            const selection = window.getSelection();
            selection.removeAllRanges();
            selection.addRange(range);
        }
        document.execCommand("formatBlock", false, styles.value);
        styles.selectedIndex = 0;
    });

    for (const [label, command] of [
        ["Bold", "bold"], ["Italic", "italic"], ["Bulleted list", "insertUnorderedList"],
        ["Numbered list", "insertOrderedList"],
    ]) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.addEventListener("mousedown", event => event.preventDefault());
        button.addEventListener("click", () => {
            editor.focus();
            document.execCommand(command);
        });
        toolbar.append(button);
    }

    editor.addEventListener("paste", event => {
        event.preventDefault();
        document.execCommand("insertText", false, event.clipboardData.getData("text/plain"));
    });
    editor.addEventListener("drop", event => event.preventDefault());
    source.before(toolbar, editor);
    source.hidden = true;
    source.form.addEventListener("submit", () => { source.value = editor.innerHTML; });
}
