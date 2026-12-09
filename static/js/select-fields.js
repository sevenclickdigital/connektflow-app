// Every <select> of the app is the same control: Tom Select's list under a field
// drawn with the select's own classes (.ts-* in styles.css), with a search box
// once the list is long. The <select> stays in the page, hidden, and is still
// what the form posts and what Alpine and HTMX listen to: picking an option
// fires its native `change`.
//
// It takes over each <select> wherever it comes from (the page, an HTMX answer,
// an Alpine template) and follows what scripts do to it afterwards: a value set
// by code (Alpine's x-model, `el.value = …`), options added or renamed, the
// `disabled` attribute, its inline style (so x-show too), form.reset(). `data-native` on a
// <select> leaves the browser's own control.
(function () {
    'use strict';

    // From this many options on, the list opens with a search box.
    var SEARCH_FROM = 10;
    var fields = new Map();
    var pending = new Set();
    var flushing = false;

    function label(id) {
        return typeof window.bbLabel === 'function' ? window.bbLabel(id) : '';
    }

    function escapeHtml(text) {
        var node = document.createElement('div');
        node.textContent = text;
        return node.innerHTML;
    }

    // What the list is made of: an option added, renamed, disabled or removed changes it.
    function signature(el) {
        return Array.prototype.map.call(el.querySelectorAll('optgroup, option'), function (node) {
            return [node.tagName, node.value || '', node.label || node.textContent, node.disabled].join('\u001f');
        }).join('\u001e');
    }

    function chosen(el) {
        return Array.prototype.map.call(el.selectedOptions, function (option) { return option.value; });
    }

    function queue(el) {
        pending.add(el);
        if (flushing) return;
        flushing = true;
        Promise.resolve().then(function () {
            flushing = false;
            var batch = Array.from(pending);
            pending.clear();
            batch.forEach(refresh);
        });
    }

    // Bring the visible control back in line with the <select>. Tom Select
    // writes the <select> too, which lands here again: nothing is done once both agree.
    function refresh(el) {
        var field = fields.get(el);
        if (!field || !el.isConnected) return;
        var control = field.control;
        var now = signature(el);
        if (now !== field.signature) {
            control.clearOptions();
            control.sync();
            field.signature = signature(el);
        } else {
            var want = chosen(el);
            if (want.join('\u001f') !== [].concat(control.items).join('\u001f')) {
                control.setValue(el.multiple ? want : (want.length ? want[0] : ''), true);
            }
        }
        if (el.disabled !== control.isDisabled) {
            if (el.disabled) control.disable(); else control.enable();
        }
        // The select's inline style is part of its look (colours set in the template) and of
        // its visibility (Alpine's x-show writes display there): the field wears the same.
        if (control.wrapper.style.cssText !== el.style.cssText) control.wrapper.style.cssText = el.style.cssText;
    }

    function mount(el) {
        if (fields.has(el) || el.tomselect || el.hasAttribute('data-native') || !window.TomSelect) return;
        // flatpickr's month menu is a <select> of its own.
        if (el.closest('.flatpickr-calendar')) return;
        var searchable = !el.multiple && el.options.length >= SEARCH_FROM;
        var settings = {
            allowEmptyOption: true,
            maxOptions: null,
            // Appended to <body>, so a window or a scrolling row can't clip the list.
            dropdownParent: 'body',
            plugins: el.multiple ? ['remove_button'] : (searchable ? ['dropdown_input'] : []),
            render: {
                no_results: function () {
                    return '<div class="no-results">' + escapeHtml(label('nothing-found')) + '</div>';
                },
            },
        };
        if (!searchable && !el.multiple) settings.controlInput = null;

        var control = new window.TomSelect(el, settings);
        // Screen readers get the visible control (a labelled combobox), not the same field twice.
        el.setAttribute('aria-hidden', 'true');
        // The list lives in <body>, outside the window or menu its select is in: a
        // click on it must not reach their "click outside" handlers, which would close them.
        control.dropdown.addEventListener('click', function (event) { event.stopPropagation(); });
        // Whether the list was open when the press began: see click().
        control.control.addEventListener('mousedown', function () { control.pressedOpen = control.isOpen; }, true);
        // The search box sits in the list; the field itself only shows the chosen option.
        if (searchable) control.control_input.placeholder = label('search');
        var field = { control: control, form: el.form, signature: signature(el) };
        field.onReset = function () { setTimeout(function () { queue(el); }); };
        if (field.form) field.form.addEventListener('reset', field.onReset);
        field.watcher = new MutationObserver(function () { queue(el); });
        field.watcher.observe(el, {
            childList: true, subtree: true, characterData: true,
            attributes: true, attributeFilter: ['disabled', 'style', 'label'],
        });
        fields.set(el, field);
        refresh(el);
    }

    // The properties a script writes to choose an option fire no event: watch them.
    function watch(proto, name, owner) {
        var native = Object.getOwnPropertyDescriptor(proto, name);
        Object.defineProperty(proto, name, {
            configurable: true,
            enumerable: native.enumerable,
            get: native.get,
            set: function (value) {
                native.set.call(this, value);
                var el = owner(this);
                if (el && fields.has(el)) queue(el);
            },
        });
    }

    // Tom Select's own way of writing the choice back moves the chosen <option>
    // to the end of the <select> and adds an empty one when nothing is chosen.
    // The options here belong to the page (Alpine's x-for, optgroups, the order
    // the server sent), so the choice is only marked on them, in place.
    function writeBack(opts) {
        var items = [].concat(this.items).map(String);
        Array.prototype.forEach.call(this.input.options, function (option) {
            var on = items.indexOf(option.value) !== -1;
            if (option.selected !== on) option.selected = on;
        });
        if (this.isSetup && !(opts && opts.silent)) this.trigger('change', this.getValue());
    }

    // The list goes under the whole field (Tom Select lines it up with the
    // field's content, inside its padding), or above it when the screen ends first.
    function place() {
        var box = this.wrapper.getBoundingClientRect();
        var list = this.dropdown;
        list.style.width = box.width + 'px';
        list.style.left = box.left + window.scrollX + 'px';
        var height = list.offsetHeight;
        var above = box.bottom + height + 8 > window.innerHeight && box.top - height - 8 > 0;
        list.style.top = (above ? box.top - height - 8 : box.bottom) + window.scrollY + 'px';
    }

    // Tom Select's click closes a list that is open. A field without a search box
    // takes the focus itself as the mouse goes down, which already opens the list:
    // the click that follows would close it at once. Only a press that began on an
    // open list closes it.
    var libraryClick;
    function click() {
        var wasOpen = this.pressedOpen;
        this.pressedOpen = null;
        if (wasOpen === false && this.isOpen) return;
        libraryClick.call(this);
    }

    function scan(root) {
        if (!root.querySelectorAll) return;
        if (root.tagName === 'SELECT') mount(root);
        root.querySelectorAll('select').forEach(mount);
    }

    // Selects swapped out of the page leave their list behind in <body>.
    function sweep() {
        fields.forEach(function (field, el) {
            if (el.isConnected) return;
            if (field.form) field.form.removeEventListener('reset', field.onReset);
            field.watcher.disconnect();
            field.control.destroy();
            fields.delete(el);
        });
    }

    function start() {
        if (!window.TomSelect) return;
        window.TomSelect.prototype.updateOriginalInput = writeBack;
        window.TomSelect.prototype.positionDropdown = place;
        libraryClick = window.TomSelect.prototype.onClick;
        window.TomSelect.prototype.onClick = click;
        watch(HTMLSelectElement.prototype, 'value', function (el) { return el; });
        watch(HTMLSelectElement.prototype, 'selectedIndex', function (el) { return el; });
        watch(HTMLOptionElement.prototype, 'selected', function (option) { return option.closest('select'); });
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
