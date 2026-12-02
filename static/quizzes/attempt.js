const form = document.querySelector("[data-autosave-url]");
const status = form.querySelector("[data-save-status]");
let pending = Promise.resolve();
let draining = false;
let submitting = false;

const inputTimers = new Map();

function saveQuestion(question) {
    if (!question || !window.htmx) return;

    const parts = Array.from(question.querySelectorAll("[data-part-response]"));
    const values = {
        question: question.dataset.question,
        csrfmiddlewaretoken: form.elements.csrfmiddlewaretoken.value,
        answer: parts.length ? parts.map(input => input.value) :
            Array.from(question.querySelectorAll("input:checked"), input => input.value).filter(Boolean),
    };
    status.textContent = "Saving answers…";
    pending = pending.then(() => window.htmx.ajax("POST", form.dataset.autosaveUrl, {
        source: status,
        target: status,
        values,
        handler: (source, { xhr }) => {
            if (xhr.status === 409) {
                window.location.reload();
            } else if (xhr.status === 200 && xhr.getResponseHeader("Content-Type")?.includes("application/json")) {
                status.textContent = "Answers saved.";
            } else if (xhr.status === 400 && xhr.getResponseHeader("Content-Type")?.includes("application/json")) {
                status.textContent = JSON.parse(xhr.responseText).error;
            } else {
                status.textContent = "Autosave failed. Use Save answers to retry.";
            }
        },
    })).catch(() => {
        status.textContent = "Autosave failed. Use Save answers to retry.";
    });
}

form.addEventListener("change", event => {
    const question = event.target.closest("[data-question]");
    window.clearTimeout(inputTimers.get(question));
    inputTimers.delete(question);
    saveQuestion(question);
});

form.addEventListener("input", event => {
    if (!event.target.matches("input[data-part-response]")) return;
    const question = event.target.closest("[data-question]");
    window.clearTimeout(inputTimers.get(question));
    inputTimers.set(question, window.setTimeout(() => {
        inputTimers.delete(question);
        saveQuestion(question);
    }, 400));
});

form.addEventListener("submit", async event => {
    if (submitting) return;
    event.preventDefault();
    if (draining) return;
    draining = true;
    for (const timer of inputTimers.values()) window.clearTimeout(timer);
    inputTimers.clear();
    const submitter = event.submitter;
    await pending;
    window.setTimeout(() => {
        submitting = true;
        if (submitter) form.requestSubmit(submitter);
        else form.requestSubmit();
    }, 0);
});

const clock = document.querySelector("[data-remaining]");
if (clock) {
    const deadline = performance.now() + Number(clock.dataset.remaining) * 1000;
    const update = () => {
        const remaining = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
        const minutes = Math.floor(remaining / 60);
        const seconds = String(remaining % 60).padStart(2, "0");
        clock.textContent = `${minutes}:${seconds}`;
        if (remaining === 0) window.setTimeout(() => window.location.reload(), 500);
        else window.setTimeout(update, 250);
    };
    update();
}
