// Keyboard flow for the row review form: Enter moves to the next value,
// Ctrl/Cmd+Enter saves the row. workspace.js calls initReviewKeys() again after it
// swaps in a freshly claimed row form.
let reviewForm = null;

function initReviewKeys() {
  reviewForm = document.querySelector("[data-review-form][data-row-review]");
  if (!reviewForm || reviewForm.dataset.keysReady) return;
  reviewForm.dataset.keysReady = "1";
  const values = [...reviewForm.querySelectorAll("[data-review-value]")];
  if (values[0]) values[0].focus();
  values.forEach((input, index) => input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.metaKey && !event.ctrlKey) {
      event.preventDefault();
      const next = values[index + 1];
      if (next) next.focus();
      else reviewForm.querySelector("[data-save-row]")?.focus();
    }
  }));
}

document.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && (event.metaKey || event.ctrlKey) && reviewForm && document.contains(reviewForm)) {
    event.preventDefault();
    reviewForm.requestSubmit();
  }
});

window.initReviewKeys = initReviewKeys;
initReviewKeys();
