(() => {
    const key = "lumilearn.appearance";
    const modes = ["system", "light", "dark", "contrast"];
    const systemTheme = window.matchMedia("(prefers-color-scheme: dark)");
    let preference = "system";
    try {
        const saved = localStorage.getItem(key);
        if (modes.includes(saved)) preference = saved;
    } catch {
        // Storage can be unavailable in some embedded or private browsing sessions.
    }
    function applyTheme() {
        document.documentElement.dataset.theme = preference === "system"
            ? (systemTheme.matches ? "dark" : "light") : preference;
    }
    applyTheme();
    systemTheme.addEventListener("change", applyTheme);
    document.addEventListener("DOMContentLoaded", () => {
        const select = document.querySelector("#appearance-mode");
        select.value = preference;
        select.parentElement.hidden = false;
        select.addEventListener("change", () => {
            preference = select.value;
            applyTheme();
            try {
                localStorage.setItem(key, preference);
            } catch {
                // Keep the current theme even if the browser cannot save it.
            }
        });
    });
})();
