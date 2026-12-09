// Every date field of the app is the same control: flatpickr's calendar under a
// field that shows the day written out ("16 Dez 2026"), in the page's language,
// while the form still posts the value a native field would (YYYY-MM-DD, or
// YYYY-MM-DDTHH:MM for a date and time).
//
// It takes over each <input type="date"> and <input type="datetime-local">,
// wherever it comes from: the page itself, an HTMX answer or an Alpine template.
// A field's `min` / `max` attributes bound the calendar, `data-min-today` stops it
// at today, `data-placeholder` replaces the "Select date…" hint and `data-native`
// leaves the browser's own control. Time fields are taken over only with
// .form-datetime.
(function () {
    'use strict';

    var SELECTOR = 'input[type="date"], input[type="datetime-local"], input.form-datetime[type="time"]';
    var nativeValue = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value');
    var fields = [];

    function label(id) {
        return typeof window.bbLabel === 'function' ? window.bbLabel(id) : '';
    }

    function options(el, portuguese) {
        var kind = el.getAttribute('type');
        var shared = { altInput: true, disableMobile: true, locale: portuguese ? 'pt' : 'default' };
        if (kind === 'time') {
            return Object.assign(shared, {
                enableTime: true,
                noCalendar: true,
                dateFormat: 'H:i',
                altFormat: portuguese ? 'H:i' : 'h:i K',
                time_24hr: portuguese,
            });
        }
        var day = portuguese ? 'j M Y' : 'M j, Y';
        Object.assign(shared, {
            dateFormat: 'Y-m-d',
            altFormat: day,
            minDate: el.hasAttribute('data-min-today') ? 'today' : el.getAttribute('min') || null,
            maxDate: el.getAttribute('max') || null,
        });
        if (kind === 'datetime-local') {
            Object.assign(shared, {
                enableTime: true,
                dateFormat: 'Y-m-d\\TH:i',
                altFormat: day + (portuguese ? ' H:i' : ' h:i K'),
                time_24hr: portuguese,
            });
        }
        return shared;
    }

    function mount(el) {
        if (el._flatpickr || el.hasAttribute('data-native') || !window.flatpickr) return;
        var lang = (document.documentElement.lang || '').toLowerCase();
        var portuguese = lang.indexOf('pt') === 0 && !!window.flatpickr.l10ns.pt;
        var isTime = el.getAttribute('type') === 'time';
        var initial = el.value;
        var picker = window.flatpickr(el, options(el, portuguese));
        var shown = picker.altInput;
        // The calendar lives in <body>, outside the window or menu its field is in: a
        // click on it must not reach their "click outside" handlers, which would close them.
        // (A click on a day already doesn't: the day is redrawn, and gone, before they look at it.)
        if (picker.calendarContainer) {
            picker.calendarContainer.addEventListener('click', function (event) { event.stopPropagation(); });
        }
        // flatpickr hands the visible field the classes, not the inline style.
        shown.style.cssText = el.style.cssText;
        shown.placeholder = el.getAttribute('data-placeholder') || label(isTime ? 'select-time' : 'select-date');

        // The visible field isn't typed in, so an optional date is emptied from the keyboard.
        shown.addEventListener('keydown', function (event) {
            if ((event.key === 'Backspace' || event.key === 'Delete') && !el.required) picker.clear();
        });

        // The field's label points at the field that is now hidden: point it at the visible one.
        if (el.id) {
            shown.id = el.id + '-shown';
            document.querySelectorAll('label[for="' + CSS.escape(el.id) + '"]').forEach(function (node) {
                node.setAttribute('for', shown.id);
            });
        }

        // A value written by a script (Alpine's :value and x-model, form code)
        // has to reach the visible field too, which only flatpickr updates.
        // flatpickr writes the field itself, also halfway through its own changes:
        // only a write from outside is handed to it.
        var writing = false;
        Object.defineProperty(el, 'value', {
            configurable: true,
            get: function () { return nativeValue.get.call(el); },
            set: function (value) {
                nativeValue.set.call(el, value);
                if (writing) return;
                var held = picker.selectedDates[0] ? picker.formatDate(picker.selectedDates[0], picker.config.dateFormat) : '';
                if ((value || '') === held) return;
                writing = true;
                try { picker.setDate(value || null, false); } finally { writing = false; }
            },
        });

        // A hidden field is left alone by form.reset(): put back what the page sent.
        // Done as the reset starts, so a value the page sets right after it stays.
        var onReset = function () { picker.setDate(initial || null, false); };
        if (el.form) el.form.addEventListener('reset', onReset);
        fields.push({ el: el, picker: picker, form: el.form, onReset: onReset });
    }

    function scan(root) {
        if (!root.querySelectorAll) return;
        if (root.matches && root.matches(SELECTOR)) mount(root);
        root.querySelectorAll(SELECTOR).forEach(mount);
    }

    // Fields swapped out of the page leave their calendar behind in <body>.
    function sweep() {
        fields = fields.filter(function (field) {
            if (field.el.isConnected) return true;
            if (field.form) field.form.removeEventListener('reset', field.onReset);
            field.picker.destroy();
            return false;
        });
    }

    function start() {
        scan(document.body);
        new MutationObserver(function (records) {
            var removed = false;
            records.forEach(function (record) {
                record.addedNodes.forEach(scan);
                if (record.removedNodes.length) removed = true;
            });
            if (removed) sweep();
        }).observe(document.body, { childList: true, subtree: true });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
