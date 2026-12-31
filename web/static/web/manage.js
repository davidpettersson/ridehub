function setSubmitting(form, isSubmitting) {
    form.dataset.submitting = isSubmitting ? 'yes' : '';
    form.querySelectorAll('[type=submit]').forEach((button) => {
        button.classList.toggle('disabled', isSubmitting);
    });
}

document.addEventListener('submit', (event) => {
    const form = event.target;
    if (form.method !== 'post' || !form.closest('.manage-page')) {
        return;
    }
    if (form.dataset.submitting) {
        event.preventDefault();
        return;
    }
    setSubmitting(form, true);
});

window.addEventListener('pageshow', () => {
    document.querySelectorAll('.manage-page form').forEach((form) => setSubmitting(form, false));
});
