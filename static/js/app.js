document.addEventListener("DOMContentLoaded", () => {

    // ==========================================
    // 1. LIGHT AND DARK MODE
    // ==========================================

    const themeButtons =
        document.querySelectorAll(".theme-toggle");

    let currentTheme =
        localStorage.getItem("theme") || "light";

    document.documentElement.dataset.theme = currentTheme;

    let categoryChart = null;

    themeButtons.forEach(button => {

        button.addEventListener("click", () => {

            currentTheme =
                currentTheme === "light" ? "dark" : "light";

            document.documentElement.dataset.theme =
                currentTheme;

            localStorage.setItem("theme", currentTheme);

            if (categoryChart) {

                categoryChart.options.plugins.legend.labels.color =
                    currentTheme === "dark"
                        ? "#e2e8f0"
                        : "#334155";

                categoryChart.update();

            }

        });

    });


    // ==========================================
    // 2. RESPONSIVE SIDEBAR
    // ==========================================

    const menuToggle =
        document.getElementById("menu-toggle");

    const sidebar =
        document.getElementById("sidebar");

    function closeSidebar() {

        if (!sidebar || !menuToggle) return;

        sidebar.classList.remove("open");

        menuToggle.setAttribute("aria-expanded", "false");

    }

    if (menuToggle && sidebar) {

        menuToggle.addEventListener("click", event => {

            event.stopPropagation();

            const opened =
                sidebar.classList.toggle("open");

            menuToggle.setAttribute(
                "aria-expanded", String(opened)
            );

        });

        document.addEventListener("click", event => {

            if (
                !sidebar.contains(event.target) &&
                !menuToggle.contains(event.target)
            ) {
                closeSidebar();
            }

        });

        document.addEventListener("keydown", event => {

            if (event.key === "Escape") {
                closeSidebar();
            }

        });

    }


    // ==========================================
    // 3. DELETE CONFIRMATION
    // ==========================================

    document.querySelectorAll("form[data-confirm]")
        .forEach(form => {

            form.addEventListener("submit", event => {

                const message =
                    form.dataset.confirm;

                if (!window.confirm(message)) {
                    event.preventDefault();
                }

            });

        });


    // ==========================================
    // 4. DISMISS NOTIFICATIONS
    // ==========================================

    document.querySelectorAll(".alert-close")
        .forEach(button => {

            button.addEventListener("click", () => {

                button.closest(".alert").remove();

            });

        });


    // ==========================================
    // 5. CATEGORY EXPENSE CHART
    // ==========================================

    const canvas =
        document.getElementById("category-chart");

    if (canvas) {

        const labels = JSON.parse(canvas.dataset.labels);
        const values = JSON.parse(canvas.dataset.values);

        const total = values.reduce(
            (sum, value) => sum + value, 0
        );

        if (total === 0 || typeof Chart === "undefined") {

            const message = document.createElement("p");

            message.className = "empty-state";

            message.textContent = total === 0
                ? "Add expenses to see your category chart."
                : "Chart unavailable. Check your internet connection.";

            canvas.replaceWith(message);

        } else {

            categoryChart = new Chart(canvas, {

                type: "doughnut",

                data: {

                    labels: labels,

                    datasets: [{

                        data: values,

                        backgroundColor: [
                            "#16a34a",
                            "#3b82f6",
                            "#8b5cf6",
                            "#f59e0b",
                            "#94a3b8"
                        ],

                        borderWidth: 0,

                        hoverOffset: 6

                    }]

                },

                options: {

                    responsive: true,

                    maintainAspectRatio: false,

                    cutout: "65%",

                    plugins: {

                        legend: {

                            position: "bottom",

                            labels: {

                                padding: 15,

                                color:
                                    currentTheme === "dark"
                                        ? "#e2e8f0"
                                        : "#334155"

                            }

                        },

                        tooltip: {

                            callbacks: {

                                label: function(context) {

                                    const amount =
                                        context.parsed;

                                    return context.label + ": " +
                                        amount.toLocaleString("en-IN", {
                                            style: "currency",
                                            currency: "INR"
                                        });

                                }

                            }

                        }

                    }

                }

            });

        }

    }


    // ==========================================
    // 6. DIARY CHARACTER COUNTER
    // ==========================================

    const note = document.getElementById("note");

    const noteCount =
        document.getElementById("note-count");

    if (note && noteCount) {

        function updateCount() {

            noteCount.textContent =
                `${note.value.length} / 10000 characters`;

        }

        note.addEventListener("input", updateCount);

        updateCount();

    }


    // ==========================================
    // 7. PROFILE PICTURE PREVIEW
    // ==========================================

    const fileInput =
        document.getElementById("profile_pic");

    const preview =
        document.getElementById("profile-preview");

    if (fileInput && preview) {

        const originalSource = preview.src;

        let objectUrl = null;

        fileInput.addEventListener("change", () => {

            if (objectUrl) {

                URL.revokeObjectURL(objectUrl);

                objectUrl = null;

            }

            const file = fileInput.files[0];

            preview.src = originalSource;

            if (!file) return;

            const allowedTypes = [
                "image/jpeg",
                "image/png",
                "image/webp"
            ];

            if (!allowedTypes.includes(file.type)) {

                alert("Select a JPG, PNG or WEBP image.");

                fileInput.value = "";

                return;

            }

            if (file.size > 2 * 1024 * 1024) {

                alert("Image must be below 2 MB.");

                fileInput.value = "";

                return;

            }

            objectUrl = URL.createObjectURL(file);

            preview.src = objectUrl;

        });

        window.addEventListener("pagehide", () => {

            if (objectUrl) {
                URL.revokeObjectURL(objectUrl);
            }

        });

    }


    // ==========================================
    // 8. HIGHLIGHT CURRENT TIMETABLE ACTIVITY
    // ==========================================

    function highlightCurrentSlot() {

        const now = new Date();

        const dayNames = [
            "Sunday",
            "Monday",
            "Tuesday",
            "Wednesday",
            "Thursday",
            "Friday",
            "Saturday"
        ];

        const currentDay = dayNames[now.getDay()];

        const hours =
            String(now.getHours()).padStart(2, "0");

        const minutes =
            String(now.getMinutes()).padStart(2, "0");

        const currentTime = `${hours}:${minutes}`;

        document.querySelectorAll("[data-day][data-start][data-end]")
            .forEach(slot => {

                const isCurrent =
                    slot.dataset.day === currentDay &&
                    currentTime >= slot.dataset.start &&
                    currentTime < slot.dataset.end;

                slot.classList.toggle(
                    "current-slot", isCurrent
                );

            });

    }

    highlightCurrentSlot();

    // Update highlighting every 30 seconds
    setInterval(highlightCurrentSlot, 30000);

});