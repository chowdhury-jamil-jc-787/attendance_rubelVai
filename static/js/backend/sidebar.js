document.querySelectorAll(".has-dropdown").forEach(item => {
    item.addEventListener("click", function (e) {
        e.stopPropagation();

        document.querySelectorAll(".has-dropdown").forEach(el => {
            if (el !== this) el.classList.remove("open");
        });

        this.classList.toggle("open");
    });
});