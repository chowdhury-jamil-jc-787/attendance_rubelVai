document.addEventListener("DOMContentLoaded", function () {
    const passwordInput = document.getElementById("password");
    const togglePassword = document.getElementById("togglePassword");
    const loginForm = document.getElementById("loginForm");
    const loginBtn = document.getElementById("loginBtn");

    if (togglePassword && passwordInput) {
        togglePassword.addEventListener("click", function () {
            const isPassword = passwordInput.type === "password";
            passwordInput.type = isPassword ? "text" : "password";
            togglePassword.textContent = isPassword ? "Hide" : "Show";
        });
    }

    if (loginForm && loginBtn) {
        loginForm.addEventListener("submit", function () {
            loginBtn.classList.add("loading");
            loginBtn.disabled = true;
        });
    }

    const blobs = document.querySelectorAll(".blob");

    document.addEventListener("mousemove", function (e) {
        const x = (e.clientX / window.innerWidth - 0.5) * 12;
        const y = (e.clientY / window.innerHeight - 0.5) * 12;

        blobs.forEach((blob, index) => {
            const speed = (index + 1) * 0.6;
            blob.style.transform = `translate(${x * speed}px, ${y * speed}px)`;
        });
    });
});