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
    setTimeout(() => setSubmitting(form, false), 10000);
});

window.addEventListener('pageshow', () => {
    document.querySelectorAll('.manage-page form').forEach((form) => setSubmitting(form, false));
});

function shiftFromStart(start, choice) {
    const moment = new Date(`${start.slice(0, 16)}Z`);
    if (isNaN(moment)) {
        return '';
    }
    if (choice.includes('@')) {
        const [days, time] = choice.split('@');
        const [hours, minutes] = time.split(':').map(Number);
        moment.setUTCDate(moment.getUTCDate() + Number(days));
        moment.setUTCHours(hours, minutes);
    } else {
        moment.setUTCMinutes(moment.getUTCMinutes() + Number(choice));
    }
    return moment.toISOString().slice(0, 16);
}

function setUpQuickChoices(select) {
    const target = document.getElementById(select.dataset.quickSet);
    const source = document.getElementById(select.dataset.quickSource);
    select.hidden = false;
    select.addEventListener('change', () => {
        if (!select.value) {
            return;
        }
        if (source.value) {
            target.value = shiftFromStart(source.value, select.value);
        } else {
            select.value = '';
            source.focus();
        }
    });
    [source, target].forEach((input) => input.addEventListener('input', () => {
        select.value = '';
    }));
}

function setUpSearch(select) {
    const options = Array.from(select.options);
    const search = document.createElement('input');
    search.type = 'search';
    search.className = 'form-control mb-2';
    search.placeholder = select.dataset.searchable;
    search.setAttribute('aria-label', select.dataset.searchable);
    search.addEventListener('input', () => {
        const query = search.value.trim().toLowerCase();
        const chosen = select.value;
        select.replaceChildren(...options.filter((option) => (
            !option.value || option.value === chosen || option.text.toLowerCase().includes(query)
        )));
        select.value = chosen;
    });
    search.addEventListener('keydown', (event) => {
        if (event.key === 'Enter') {
            event.preventDefault();
            select.focus();
        }
    });
    select.before(search);
}

document.addEventListener('DOMContentLoaded', () => {
    document.querySelector('.manage-nav .active')?.scrollIntoView({block: 'nearest', inline: 'center'});
    document.querySelectorAll('[data-quick-set]').forEach(setUpQuickChoices);
    document.querySelectorAll('[data-searchable]').forEach(setUpSearch);
});

window.addEventListener('load', () => {
    document.querySelectorAll('.manage-page [role=textbox]').forEach((editor) => {
        const label = editor.closest('.mb-3')?.querySelector('label');
        if (label) {
            editor.setAttribute('aria-label', label.textContent.trim());
            label.addEventListener('click', () => editor.focus());
        }
    });
});
