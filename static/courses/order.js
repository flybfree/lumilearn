for (const list of document.querySelectorAll("[data-order]")) {
    let dragged = null;
    const currentList = element => element.closest("[data-order]") === list;
    const itemFor = element => {
        let item = element;
        while (item && item.parentElement !== list) item = item.parentElement;
        return item;
    };

    list.addEventListener("click", event => {
        const button = event.target.closest("[data-move]");
        if (!button || !currentList(button)) return;
        const item = itemFor(button);
        if (button.dataset.move === "up" && item.previousElementSibling) {
            item.previousElementSibling.before(item);
        }
        if (button.dataset.move === "down" && item.nextElementSibling) {
            item.nextElementSibling.after(item);
        }
        button.focus();
    });

    list.addEventListener("dragstart", event => {
        if (!event.target.matches("[data-drag]") || !currentList(event.target)) return;
        dragged = itemFor(event.target);
        event.dataTransfer.setData("text/plain", list.dataset.order);
        event.dataTransfer.effectAllowed = "move";
    });
    list.addEventListener("dragover", event => {
        if (dragged && itemFor(event.target) !== dragged) event.preventDefault();
    });
    list.addEventListener("drop", event => {
        const target = itemFor(event.target);
        if (!dragged || !target || target === dragged) return;
        event.preventDefault();
        const items = Array.from(list.children);
        if (items.indexOf(dragged) < items.indexOf(target)) target.after(dragged);
        else target.before(dragged);
        dragged = null;
    });
    list.addEventListener("dragend", () => { dragged = null; });
}
