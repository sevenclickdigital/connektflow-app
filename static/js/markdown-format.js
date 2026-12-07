// Formatting put on a textarea's selection: what a formatting toolbar and its keyboard
// shortcuts do.
// - Markdown marks, for texts the application renders: the e-mail editor
//   (email_center/partials/_editor_script.html) and the task windows' description and
//   briefing (tasks/partials/_markdown_tabs.html).
// - Bold and italic letters for a post's caption (the composer and the task windows'
//   "Post caption"), which the networks publish as plain text: the letters themselves are
//   swapped for Unicode's bold or italic ones.
(function () {
    'use strict';

    var LINE_MARKS = {
        heading: { test: /^# /, add: function () { return '# '; } },
        subheading: { test: /^## /, add: function () { return '## '; } },
        bullet: { test: /^[-*] /, add: function () { return '- '; } },
        number: { test: /^\d+\. /, add: function (index) { return (index + 1) + '. '; } },
        quote: { test: /^> ?/, add: function () { return '> '; } },
    };
    var ANY_LINE_MARK = /^(#{1,6} |[-*] |\d+\. |> ?)/;

    // Replaces start..end of ``field`` through the browser's own typing, so
    // Ctrl+Z undoes it and whoever listens to "input" hears the change.
    function replace(field, start, end, text, selectStart, selectEnd) {
        field.focus();
        field.setSelectionRange(start, end);
        if (!document.execCommand('insertText', false, text)) {
            field.setRangeText(text, start, end, 'end');
            field.dispatchEvent(new Event('input', { bubbles: true }));
        }
        field.setSelectionRange(selectStart, selectEnd);
    }

    // ``mark`` on both sides of the selection (``placeholder`` when nothing is selected).
    function wrap(area, mark, placeholder) {
        var start = area.selectionStart;
        var end = area.selectionEnd;
        var inner = area.value.slice(start, end) || placeholder || '';
        replace(area, start, end, mark + inner + mark, start + mark.length, start + mark.length + inner.length);
    }

    // The selection as a link's label, its address selected to be typed over.
    function link(area, placeholder) {
        var start = area.selectionStart;
        var end = area.selectionEnd;
        var label = area.value.slice(start, end) || placeholder || '';
        var url = 'https://';
        var urlStart = start + label.length + 3;
        replace(area, start, end, '[' + label + '](' + url + ')', urlStart, urlStart + url.length);
    }

    // Puts (or, when every selected line has it, takes off) a line mark: "heading",
    // "subheading", "bullet", "number" or "quote". An empty heading gets ``titlePlaceholder``.
    function lines(area, kind, titlePlaceholder) {
        var mark = LINE_MARKS[kind];
        var isHeading = kind === 'heading' || kind === 'subheading';
        var value = area.value;
        var start = value.lastIndexOf('\n', area.selectionStart - 1) + 1;
        var end = value.indexOf('\n', area.selectionEnd);
        if (end === -1) end = value.length;
        var rows = value.slice(start, end).split('\n');
        if (rows.every(function (row) { return mark.test.test(row); })) {
            rows = rows.map(function (row) { return row.replace(mark.test, ''); });
        } else {
            rows = rows.map(function (row, index) {
                return mark.add(index) + (row.replace(ANY_LINE_MARK, '') || (isHeading ? titlePlaceholder || '' : ''));
            });
        }
        var text = rows.join('\n');
        replace(area, start, end, text, start, start + text.length);
    }

    // Unicode's sans-serif bold and italic alphabets (Mathematical Alphanumeric Symbols):
    // where each run of A-Z, a-z and 0-9 starts. Italic has no digits, and neither has
    // accented letters, which stay as they are.
    var LETTER_STYLES = {
        bold: { upper: 0x1D5D4, lower: 0x1D5EE, digit: 0x1D7EC },
        italic: { upper: 0x1D608, lower: 0x1D622 },
    };
    var LETTER_RUNS = [['upper', 65, 26], ['lower', 97, 26], ['digit', 48, 10]];
    // What a network reads as text and must stay plain: links, hashtags and mentions.
    var KEPT_PLAIN = /(https?:\/\/\S+|www\.\S+|[#@][^\s#@]+)/;

    function plainLetters(text) {
        return Array.from(text).map(function (char) {
            var code = char.codePointAt(0);
            for (var name in LETTER_STYLES) {
                for (var i = 0; i < LETTER_RUNS.length; i++) {
                    var run = LETTER_RUNS[i];
                    var first = LETTER_STYLES[name][run[0]];
                    if (first && code >= first && code < first + run[2]) return String.fromCharCode(run[1] + code - first);
                }
            }
            return char;
        }).join('');
    }

    function styledLetters(text, style) {
        return Array.from(text).map(function (char) {
            var code = char.codePointAt(0);
            for (var i = 0; i < LETTER_RUNS.length; i++) {
                var run = LETTER_RUNS[i];
                var first = LETTER_STYLES[style][run[0]];
                if (first && code >= run[1] && code < run[1] + run[2]) return String.fromCodePoint(first + code - run[1]);
            }
            return char;
        }).join('');
    }

    // The selection (or the word the cursor is in) in bold or italic letters; in plain
    // ones again when it already was in that style.
    function unicode(area, style) {
        var value = area.value;
        var start = area.selectionStart;
        var end = area.selectionEnd;
        if (start === end) {
            while (start > 0 && !/\s/.test(value[start - 1])) start--;
            while (end < value.length && !/\s/.test(value[end])) end++;
            if (start === end) return;
        }
        var selected = value.slice(start, end);
        var plain = plainLetters(selected);
        var styled = plain.split(KEPT_PLAIN).map(function (part, index) {
            return index % 2 ? part : styledLetters(part, style);
        }).join('');
        var text = styled === selected ? plain : styled;
        replace(area, start, end, text, start, start + text.length);
    }

    // A toolbar (role="toolbar") says which textarea it formats and the words an empty
    // selection gets: data-field (the textarea's id), data-text and data-title.
    function apply(area, bar, action, arg) {
        var data = bar ? bar.dataset : {};
        if (action === 'wrap') wrap(area, arg, data.text);
        else if (action === 'link') link(area, data.text);
        else if (action === 'lines') lines(area, arg, data.title);
        else if (action === 'unicode') unicode(area, arg);
    }

    // A toolbar button's click: ``action`` ("wrap", "link", "lines" or "unicode") with its mark, kind or style.
    function toolbar(button, action, arg) {
        var bar = button.closest('[role="toolbar"]');
        var area = document.getElementById(bar.dataset.field);
        if (area) apply(area, bar, action, arg);
    }

    // On a textarea's keydown: Ctrl/Cmd + B (bold), I (italic) and K (link).
    function shortcut(event) {
        if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
        var actions = { b: ['wrap', '**'], i: ['wrap', '*'], k: ['link'] };
        var action = actions[(event.key || '').toLowerCase()];
        if (!action) return;
        event.preventDefault();
        var area = event.target;
        var bar = Array.from(document.querySelectorAll('[role="toolbar"][data-field]')).find(function (el) {
            return el.dataset.field === area.id;
        });
        apply(area, bar, action[0], action[1]);
    }

    // On a caption's keydown: Ctrl/Cmd + B (bold letters) and I (italic letters).
    function captionShortcut(event) {
        if (!(event.ctrlKey || event.metaKey) || event.altKey || event.shiftKey) return;
        var style = { b: 'bold', i: 'italic' }[(event.key || '').toLowerCase()];
        if (!style) return;
        event.preventDefault();
        unicode(event.target, style);
    }

    window.markdownFormat = {
        replace: replace, wrap: wrap, link: link, lines: lines, unicode: unicode,
        toolbar: toolbar, shortcut: shortcut, captionShortcut: captionShortcut,
    };
})();
