const formset = document.querySelector("[data-inline-forms]");
const rows = formset.querySelector("[data-rows]");
const template = formset.querySelector("[data-empty-form]");
const add = formset.querySelector("[data-add-row]");
const total = formset.querySelector('input[name$="-TOTAL_FORMS"]');
const maximum = formset.querySelector('input[name$="-MAX_NUM_FORMS"]');

function appendQuizEditorRow() {
    if (Number(total.value) >= Number(maximum.value)) return null;
    const nextRow = document.createElement("template");
    nextRow.innerHTML = template.innerHTML.replaceAll("__prefix__", total.value);
    const added = rows.appendChild(nextRow.content.firstElementChild);
    total.value = Number(total.value) + 1;
    return added;
}

if (add) {
    add.hidden = Number(total.value) >= Number(maximum.value);
    add.addEventListener("click", () => {
        const added = appendQuizEditorRow();
        add.hidden = Number(total.value) >= Number(maximum.value);
        added?.querySelector("input:not([type=hidden]), textarea, select")?.focus();
    });
}

const type = document.querySelector("#id_question_type");
const correct = document.querySelector("#id_correct_boolean");
if (type && correct) {
    const key = document.querySelector("#id_answer_key");
    const capitalization = document.querySelector("#id_case_sensitive");
    const instructions = document.querySelector("[data-question-instructions]");
    const examples = {
        shortanswer: "Enter one accepted answer per line. Optional columns: answer | credit | feedback. Use * as a wildcard.",
        numerical: "Enter one numeric answer per line. Optional columns: number | tolerance | credit | feedback.",
        matching: "Enter one pair per line as prompt | choice. To add a distractor, leave the prompt empty: | distractor.",
        cloze: "Write blanks in the question text using Moodle Cloze syntax. Example: The capital is {1:SHORTANSWER:=Paris}.",
    };
    function toggleAnswerFields() {
        const isBoolean = type.value === "truefalse";
        const custom = Object.hasOwn(examples, type.value);
        correct.parentElement.hidden = !isBoolean;
        key.parentElement.hidden = !custom || type.value === "cloze";
        capitalization.parentElement.hidden = type.value !== "shortanswer";
        formset.hidden = isBoolean || custom;
        instructions.textContent = examples[type.value] ?? "";
        instructions.hidden = !custom;
    }
    type.addEventListener("change", toggleAnswerFields);
    toggleAnswerFields();
}
