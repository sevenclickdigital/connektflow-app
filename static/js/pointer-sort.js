// Drag to reorder the children of a row that may wrap onto several lines: the composer's
// carousel thumbnails and the pieces of an art set in a task's window.
//
// Pointer events rather than HTML5 drag-and-drop: the native API renders a translucent
// ghost and moves nothing until the drop, which reads as broken next to the sortable grids
// people know. Here the child follows the pointer and its neighbours shift live.
//
// Call it from the row's pointerdown:
//
//   pointerSort(event, {
//     list,        // the row: the element whose children are ordered
//     items,       // selector of the children that hold a place in the order
//     grab,        // selector of the children that can be lifted (default: items)
//     handle,      // selector of what, inside a child, starts a drag (default: anywhere in it)
//     ignore,      // selector of what, inside a child, never starts a drag (its buttons)
//     liftedClass, // class of the child while it follows the pointer
//     gapClass,    // classes of the gap it will drop into
//     sorted,      // called with the row after a drop
//   })
//
// The page styles the lifted child (position: fixed, pointer-events: none) and the gap, and
// keeps the browser's own drag out of the row (dragstart prevented on it): an image pressed
// and moved is otherwise dragged natively, which cancels the pointer before the child lifts.
(function () {
    'use strict';

    // Not a drag until the pointer travels this far: a plain click must stay a click.
    var TRAVEL = 4;
    var drag = null;

    // The child the gap goes before with the pointer at (x, y), null for the end of the row.
    // By line first (what sits on a line shares its top; the gap counts, it may be alone on
    // one), then by the middle of each child on that line.
    function childAfterGap(list, gap, items, x, y) {
        var lines = [];
        Array.from(list.children).forEach(function (el) {
            if (el !== gap && !el.matches(items)) return;
            var box = el.getBoundingClientRect();
            var line = lines[lines.length - 1];
            if (!line || Math.abs(line.top - box.top) >= 2) {
                line = { top: box.top, bottom: box.bottom, children: [] };
                lines.push(line);
            }
            line.bottom = Math.max(line.bottom, box.bottom);
            if (el !== gap) line.children.push({ el: el, box: box });
        });
        if (!lines.length) return null;
        var at = lines.findIndex(function (line) { return y < line.bottom; });
        if (at === -1) at = lines.length - 1;
        var onLine = lines[at].children.find(function (entry) { return x < entry.box.left + entry.box.width / 2; });
        if (onLine) return onLine.el;
        var next = lines.slice(at + 1).find(function (line) { return line.children.length; });
        return next ? next.children[0].el : null;
    }

    function lift() {
        var child = drag.child;
        drag.active = true;
        // A gap of the same size stands in for the child, so the row keeps its shape while
        // the child floats above it.
        var gap = document.createElement(child.tagName);
        gap.className = drag.options.gapClass;
        gap.style.width = drag.width + 'px';
        gap.style.height = drag.height + 'px';
        child.after(gap);
        drag.gap = gap;

        child.classList.add(drag.options.liftedClass);
        child.style.width = drag.width + 'px';
        child.style.height = drag.height + 'px';
        // On the body for the duration: position: fixed resolves against the nearest
        // transformed ancestor, and a window's entrance animation supplies one.
        document.body.appendChild(child);
        // Nothing on the page should look selectable while sorting.
        document.body.style.cursor = 'grabbing';
        document.body.style.userSelect = 'none';
        if (window.getSelection) window.getSelection().removeAllRanges();
    }

    function onMove(event) {
        if (!drag || event.pointerId !== drag.pointerId) return;
        if (!drag.active) {
            if (Math.hypot(event.clientX - drag.startX, event.clientY - drag.startY) < TRAVEL) return;
            lift();
        }
        event.preventDefault();
        drag.child.style.left = (event.clientX - drag.offsetX) + 'px';
        drag.child.style.top = (event.clientY - drag.offsetY) + 'px';

        // The gap is what holds the place open: moving it slides the neighbours.
        var list = drag.list;
        var before = childAfterGap(list, drag.gap, drag.options.items, event.clientX, event.clientY);
        if (before) {
            if (drag.gap.nextElementSibling !== before) list.insertBefore(drag.gap, before);
        } else if (list.lastElementChild !== drag.gap) {
            list.appendChild(drag.gap);
        }
    }

    function onUp(event) {
        if (!drag || event.pointerId !== drag.pointerId) return;
        var done = drag;
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onUp);
        drag = null;
        if (!done.active) return;

        // Into the gap. A swap that redrew the row mid-drag took the gap with it: the child
        // goes back at the end of the row, or away with a row that is gone too.
        if (done.gap.isConnected) done.gap.replaceWith(done.child);
        else if (done.list.isConnected) done.list.appendChild(done.child);
        else done.child.remove();
        done.child.classList.remove(done.options.liftedClass);
        ['left', 'top', 'width', 'height'].forEach(function (side) { done.child.style[side] = ''; });
        document.body.style.cursor = '';
        document.body.style.userSelect = '';

        // The press that moved a child is not a click on it.
        var swallow = function (click) { click.stopPropagation(); click.preventDefault(); };
        window.addEventListener('click', swallow, true);
        setTimeout(function () { window.removeEventListener('click', swallow, true); }, 0);

        if (done.list.isConnected && done.options.sorted) done.options.sorted(done.list);
    }

    window.pointerSort = function (event, options) {
        // Left button only, never from a control inside the child (from its handle alone, when
        // it has one), and one drag at a time.
        if (drag || event.button !== 0 || (options.ignore && event.target.closest(options.ignore))) return;
        var list = options.list;
        var child = list ? event.target.closest(options.items) : null;
        if (!child || child.parentElement !== list || !child.matches(options.grab || options.items)) return;
        if (options.handle) {
            var handle = event.target.closest(options.handle);
            if (!handle || !child.contains(handle)) return;
        }
        // A single child has no order to change.
        if (list.querySelectorAll(options.items).length < 2) return;

        var box = child.getBoundingClientRect();
        drag = {
            options: options,
            list: list,
            child: child,
            pointerId: event.pointerId,
            // Where in the child the pointer grabbed it, so it doesn't jump on the first move.
            offsetX: event.clientX - box.left,
            offsetY: event.clientY - box.top,
            width: box.width,
            height: box.height,
            startX: event.clientX,
            startY: event.clientY,
            active: false,
        };
        // On window, not on the child: the drag moves it to the body, away from the row's listeners.
        window.addEventListener('pointermove', onMove);
        window.addEventListener('pointerup', onUp);
        window.addEventListener('pointercancel', onUp);
    };
})();
