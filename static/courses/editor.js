const source = document.querySelector("#id_text");
const initial = document.querySelector("#editor-initial-html");
const outlineBlocks = "h1, h2, h3, h4, h5, h6, p";
const blockContent = `${outlineBlocks}, ul, ol, div, blockquote, pre, table, hr`;

function isBlock(node) {
    return node instanceof Element && node.matches(blockContent);
}

function styleListItem(item, tag, preserveExisting = false) {
    const inline = [];
    for (const node of item.childNodes) {
        if (isBlock(node)) break;
        inline.push(node);
    }
    const first = item.childNodes[inline.length];
    if (first instanceof Element && first.matches(outlineBlocks) && !inline.some(node => node.textContent.trim())) {
        if (preserveExisting || first.localName === tag) return first;
        const replacement = document.createElement(tag);
        replacement.append(...first.childNodes);
        first.replaceWith(replacement);
        return replacement;
    }
    if (!inline.length) return null;
    const heading = document.createElement(tag);
    item.prepend(heading);
    heading.append(...inline);
    return heading;
}

function normalizeOutline(editor) {
    for (const heading of Array.from(editor.querySelectorAll(outlineBlocks)).reverse()) {
        if (!Array.from(heading.children).some(isBlock)) continue;
        let inline = heading.cloneNode(false);
        const fragment = document.createDocumentFragment();
        for (const child of Array.from(heading.childNodes)) {
            if (!isBlock(child)) {
                inline.append(child);
                continue;
            }
            if (inline.hasChildNodes()) fragment.append(inline);
            inline = heading.cloneNode(false);
            if (child.matches("ul, ol")) {
                for (const item of child.children) {
                    if (item.matches("li")) styleListItem(item, heading.localName, true);
                }
            }
            fragment.append(child);
        }
        if (inline.hasChildNodes()) fragment.append(inline);
        heading.replaceWith(fragment);
    }
}

function listItemAt(node) {
    return (node instanceof Element ? node : node.parentElement)?.closest("li");
}

function styleSelectedList(range, tag, selection) {
    if (!range) return false;
    const start = listItemAt(range.startContainer);
    const end = listItemAt(range.endContainer);
    if (!start || !end || start.parentElement !== end.parentElement) return false;
    const { anchorNode, anchorOffset, focusNode, focusOffset, isCollapsed } = selection;
    const items = Array.from(start.parentElement.children);
    const styled = items.slice(items.indexOf(start), items.indexOf(end) + 1)
        .map(item => styleListItem(item, tag)).filter(Boolean);
    if (styled.length) {
        const first = styled[0];
        const last = styled[styled.length - 1];
        if (anchorNode.isConnected && focusNode.isConnected && anchorNode.nodeType === Node.TEXT_NODE &&
            focusNode.nodeType === Node.TEXT_NODE) {
            selection.setBaseAndExtent(anchorNode, anchorOffset, focusNode, focusOffset);
        } else if (isCollapsed) selection.collapse(first, 0);
        else selection.setBaseAndExtent(first, 0, last, last.childNodes.length);
    }
    return true;
}

if (source && initial) {
    const editor = document.createElement("div");
    editor.id = "rich-text";
    editor.contentEditable = "true";
    editor.setAttribute("role", "textbox");
    editor.setAttribute("aria-label", "Text");
    editor.setAttribute("aria-multiline", "true");
    editor.style.cssText = "border: 1px solid; min-height: 8rem; padding: .5rem; max-width: 45rem";
    editor.innerHTML = JSON.parse(initial.textContent);
    normalizeOutline(editor);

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
        const selection = window.getSelection();
        if (range && editor.contains(range.commonAncestorContainer)) {
            selection.removeAllRanges();
            selection.addRange(range);
        }
        const activeRange = selection.rangeCount ? selection.getRangeAt(0) : null;
        if (!styleSelectedList(activeRange, styles.value, selection)) {
            document.execCommand("formatBlock", false, styles.value);
            normalizeOutline(editor);
        }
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
            if (command.startsWith("insert")) normalizeOutline(editor);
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
    source.form.addEventListener("submit", () => {
        normalizeOutline(editor);
        source.value = editor.innerHTML;
    });
}
