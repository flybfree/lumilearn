for (const control of document.querySelectorAll("[data-copy-link]")) {
    const input = control.querySelector("input");
    const status = control.querySelector("[role=status]");
    control.querySelector("button").addEventListener("click", async () => {
        try {
            await navigator.clipboard.writeText(input.value);
            status.textContent = "Link copied.";
        } catch {
            input.focus();
            input.select();
            status.textContent = "Link selected. Use your device’s Copy command.";
        }
    });
}
