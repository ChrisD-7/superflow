(() => {
  const root = document.documentElement;
  const themeBtn = document.getElementById("theme-toggle");

  function applyTheme(theme) {
    const next = theme === "light" ? "light" : "dark";
    root.setAttribute("data-theme", next);
    if (themeBtn) {
      themeBtn.textContent = next === "dark" ? "Light" : "Dark";
      themeBtn.setAttribute(
        "aria-label",
        next === "dark" ? "Switch to light mode" : "Switch to dark mode"
      );
      themeBtn.setAttribute("aria-pressed", String(next === "light"));
    }
    try {
      localStorage.setItem("superflow-theme", next);
    } catch {
      // Ignore storage errors in restricted browsing contexts.
    }
  }

  let savedTheme = "dark";
  try {
    const stored = localStorage.getItem("superflow-theme");
    if (stored === "light" || stored === "dark") savedTheme = stored;
  } catch {
    // Keep dark default.
  }
  applyTheme(savedTheme);

  if (themeBtn) {
    themeBtn.addEventListener("click", () => {
      const current = root.getAttribute("data-theme");
      applyTheme(current === "dark" ? "light" : "dark");
    });
  }

  const copyBtn = document.getElementById("copy-cmd");
  const cmdEl = document.getElementById("linux-cmd");
  const statusEl = document.getElementById("copy-status");

  if (copyBtn && cmdEl) {
    let resetTimer;
    copyBtn.addEventListener("click", async () => {
      const text = cmdEl.textContent.trim();
      try {
        await navigator.clipboard.writeText(text);
        copyBtn.textContent = "Commands copied";
        if (statusEl) statusEl.textContent = "Ready to paste in your terminal.";
      } catch {
        const range = document.createRange();
        range.selectNodeContents(cmdEl);
        const selection = window.getSelection();
        selection.removeAllRanges();
        selection.addRange(range);
        if (statusEl) statusEl.textContent = "Selected. Press Ctrl+C to copy.";
      }
      clearTimeout(resetTimer);
      resetTimer = setTimeout(() => {
        copyBtn.textContent = "Copy commands";
        if (statusEl) statusEl.textContent = "";
      }, 2600);
    });
  }
})();
