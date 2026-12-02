const picker = document.querySelector("[data-bank-picker]");
const bank = picker.querySelector("select");
const search = picker.querySelector("[data-bank-search]");
const results = picker.querySelector("[data-bank-results]");
const status = picker.querySelector("[data-bank-status]");
const previous = picker.querySelector("[data-bank-prev]");
const next = picker.querySelector("[data-bank-next]");
const addSelected = picker.querySelector("[data-bank-add]");
const selected = new Map();
let page = 1;
let requestNumber = 0;

function addedQuestions() {
    return new Set(Array.from(rows.children).filter(row =>
        !row.querySelector('input[name$="-DELETE"]')?.checked
    ).map(row => row.querySelector('input[name$="-question"]').value));
}

function showSelection() {
    addSelected.disabled = selected.size === 0;
    addSelected.textContent = selected.size ? `Add selected questions (${selected.size})` : "Add selected questions";
}

async function loadBank(targetPage = 1) {
    const request = ++requestNumber;
    const query = new URLSearchParams({ category: bank.value, q: search.value, page: targetPage });
    status.textContent = "Loading questions…";
    try {
        const response = await fetch(`${picker.dataset.bankUrl}?${query}`);
        if (!response.ok) throw new Error("Could not load questions");
        const payload = await response.json();
        if (request !== requestNumber) return;
        page = payload.page;
        previous.disabled = page <= 1;
        next.disabled = page >= payload.pages;
        status.textContent = `${payload.total} questions · Page ${page} of ${payload.pages}`;
        const alreadyAdded = addedQuestions();
        results.replaceChildren();
        for (const question of payload.questions) {
            const item = document.createElement("li");
            const label = document.createElement("label");
            const box = document.createElement("input");
            const identifier = String(question.id);
            box.type = "checkbox";
            box.disabled = alreadyAdded.has(identifier);
            box.checked = box.disabled || selected.has(identifier);
            box.addEventListener("change", () => {
                if (box.checked) selected.set(identifier, question);
                else selected.delete(identifier);
                showSelection();
            });
            label.append(box, ` ${question.name} · ${question.bank} · ${question.type}`);
            if (box.disabled) label.append(" (added)");
            item.append(label);
            results.append(item);
        }
    } catch {
        if (request === requestNumber) status.textContent = "Could not load questions. Use Search to retry.";
    }
}

bank.addEventListener("change", () => loadBank());
picker.querySelector("[data-bank-filter]").addEventListener("click", () => loadBank());
search.addEventListener("keydown", event => {
    if (event.key === "Enter") {
        event.preventDefault();
        loadBank();
    }
});
previous.addEventListener("click", () => loadBank(page - 1));
next.addEventListener("click", () => loadBank(page + 1));
rows.addEventListener("change", event => {
    if (event.target.name.endsWith("-DELETE")) loadBank(page);
});
addSelected.addEventListener("click", async () => {
    const existing = addedQuestions();
    let position = Math.max(0, ...Array.from(rows.querySelectorAll('input[name$="-position"]'),
        input => Number(input.value) || 0));
    for (const [id, question] of selected) {
        if (!existing.has(id)) {
            const removed = Array.from(rows.children).find(row =>
                row.querySelector('input[name$="-question"]').value === id
            );
            if (removed) {
                removed.querySelector('input[name$="-DELETE"]').checked = false;
            } else {
                const row = appendQuizEditorRow();
                if (!row) break;
                row.querySelector("[data-question-caption]").textContent = question.name;
                row.querySelector('input[name$="-question"]').value = id;
                row.querySelector('input[name$="-position"]').value = ++position;
                row.querySelector('input[name$="-mark"]').value = question.mark;
            }
        }
        selected.delete(id);
    }
    showSelection();
    await loadBank(page);
    if (selected.size) status.textContent = "This quiz has reached its question limit.";
});

loadBank();
