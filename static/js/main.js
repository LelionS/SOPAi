// Ollama status on page load (for standalone pages that include main.js)
window.addEventListener('DOMContentLoaded', () => {
  if (!document.getElementById('sbModelInfo')) return; // only on chat page
  checkOllama && checkOllama();
});
