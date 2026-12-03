/**
 * The inbox reply box (templates/inbox/partials/_reply_composer.html).
 *
 * Loaded once by the inbox pages rather than inside the partial: the partial
 * arrives through htmx swaps, and the component has to exist before Alpine
 * initialises the swapped markup. Needs static/js/emoji-picker.js and the
 * `inbox-emoji` json_script on the page.
 *
 * At rest the box is one line: `expanded` (in use: focused, holding text or a
 * quote, or with one of its pickers open) shows the tools and the buttons.
 *
 * options: { limit, canSend, firstName }. `limit` is the platform's maximum
 * reply length in characters (0 when unknown). `editing` is the rewrite of the
 * answer a Google review already has (editReply), the only reply it holds.
 *
 * `quote` is the customer's message the reply quotes ({ id, name, text }),
 * picked on its bubble: the bubble's menu (inboxMessageMenu, below) announces
 * it with an `inbox-quote` window event, since the two live in different
 * Alpine scopes.
 *
 * Sending is slow (the platform answers inside the request), so the box
 * empties at once and the text shows as a "sending" bubble in the chat
 * (`inbox-sending` / `inbox-sent` window events, drawn by _message_panel.html).
 * Nothing else can be sent until the answer arrives. A reply the platform
 * refuses comes back with the panel redrawn, kept above the box as a failed
 * reply to retry; one that could not even be recorded (`HX-Reply-Failed`)
 * puts the text back in the box.
 */
window.inboxReply = function (options) {
  return {
    ...window.emojiPicker('inbox-emoji'),
    mode: 'reply',
    noteText: '',
    replyText: '',
    limit: options.limit || 0,
    canSend: Boolean(options.canSend),
    firstName: options.firstName || '',
    savedOpen: false,
    savedQuery: '',
    templatesOpen: false,
    quote: null,
    sending: null,
    focused: false,
    editing: false,

    get expanded() {
      if (this.mode === 'note') return this.focused || this.noteText.length > 0;
      return this.focused || this.replyText.length > 0 || Boolean(this.quote) || this.savedOpen || this.showEmoji || this.templatesOpen;
    },

    /* Focus left the composer: an empty box goes back to one line. */
    rest() {
      this.focused = false;
      this.$nextTick(() => {
        if (this.expanded) return;
        const el = this.field();
        if (el) this.reset(el);
      });
    },

    /* Drawn again by redrawKeeping: what was being written, reply or note, comes back. */
    init() {
      const kept = window.inboxReplyKept;
      if (!kept) return;
      window.inboxReplyKept = null;
      /* Only for the conversation it was written in: a redraw that failed must not hand the text to the next one opened. */
      const panel = this.$el.querySelector('[data-panel-url]');
      if (!panel || panel.dataset.panelUrl !== kept.url) return;
      this.replyText = kept.text;
      this.quote = kept.quote;
      this.noteText = kept.note || '';
      if (kept.mode) this.mode = kept.mode;
      this.$nextTick(() => { if (this.$refs.reply) this.grow(this.$refs.reply); });
    },

    /* Draw the conversation panel again (its saved replies changed, or its reply box may unlock) without losing the reply or the note in progress. */
    redrawKeeping(url) {
      window.inboxReplyKept = { url, text: this.replyText, quote: this.quote, note: this.noteText, mode: this.mode };
      htmx.ajax('GET', url, { target: '#inbox-detail-panel', swap: 'innerHTML' });
    },

    /* The conversation moved while this box could not send: the customer may
       have written, which opens the reply window, so the panel is asked again. */
    unlockIfChanged() {
      const holder = this.$root.querySelector('[data-panel-url]');
      if (!this.canSend && holder && holder.dataset.panelUrl) this.redrawKeeping(holder.dataset.panelUrl);
    },

    /* Rewrite the answer a Google review already has: the box opens holding it. */
    editReply(body) {
      this.editing = true;
      this.replyText = body;
      this.$nextTick(() => { this.$refs.reply.focus(); this.grow(this.$refs.reply); });
    },

    setQuote(detail) {
      this.mode = 'reply';
      this.quote = detail;
      this.$nextTick(() => { if (this.$refs.reply) this.$refs.reply.focus(); });
    },

    get count() { return [...this.replyText].length; },
    get over() { return this.limit > 0 && this.count > this.limit; },
    get sendable() { return this.canSend && !this.sending && !this.over && this.replyText.trim().length > 0; },

    /* The form's own request only: its "save as draft" button posts from inside it. */
    sendStarted(event) {
      if (event.detail.elt !== event.currentTarget) return;
      this.sending = { text: this.replyText, quote: this.quote };
      this.replyText = '';
      this.quote = null;
      this.reset(this.$refs.reply);
      this.$dispatch('inbox-sending', { text: this.sending.text });
    },

    sendFinished(event) {
      if (event.detail.elt !== event.currentTarget || !this.sending) return;
      const refused = !event.detail.successful || event.detail.xhr.getResponseHeader('HX-Reply-Failed');
      if (refused && !this.replyText) {
        this.replyText = this.sending.text;
        this.quote = this.sending.quote;
        this.$nextTick(() => this.grow(this.$refs.reply));
      }
      this.sending = null;
      this.$dispatch('inbox-sent');
    },

    field() { return this.mode === 'note' ? this.$refs.note : this.$refs.reply; },

    /* Insert at the cursor of whichever box is showing. */
    insert(text) {
      const key = this.mode === 'note' ? 'noteText' : 'replyText';
      const el = this.field();
      const value = this[key];
      const start = el ? (el.selectionStart ?? value.length) : value.length;
      const end = el ? (el.selectionEnd ?? start) : start;
      this[key] = value.slice(0, start) + text + value.slice(end);
      this.$nextTick(() => {
        if (!el) return;
        el.focus();
        const at = start + text.length;
        el.setSelectionRange(at, at);
        this.grow(el);
      });
    },

    insertEmoji(char) { this.insert(char); },

    useSaved(body) {
      this.mode = 'reply';
      this.replyText = this.replyText.trim() ? this.replyText.replace(/\s*$/, '\n') + body : body;
      this.savedOpen = false;
      this.savedQuery = '';
      this.$nextTick(() => { this.$refs.reply.focus(); this.grow(this.$refs.reply); });
    },

    savedMatches(el) {
      const q = this.savedQuery.trim().toLowerCase();
      return !q || el.dataset.search.includes(q);
    },

    /* The box grows with its text up to 12rem, then scrolls. */
    grow(el) {
      el.style.height = 'auto';
      el.style.height = Math.min(el.scrollHeight, 192) + 'px';
    },

    /* Enter sends, Shift+Enter breaks the line. IME composition is left alone. */
    onEnter(event) {
      if (event.shiftKey || event.isComposing) return;
      event.preventDefault();
      if (this.mode === 'reply' && !this.sendable) return;
      if (this.mode === 'note' && !this.noteText.trim()) return;
      event.target.form.requestSubmit();
    },

    reset(el) {
      el.style.height = '';
    },
  };
};

/**
 * A WhatsApp template in the composer's template window
 * (templates/inbox/partials/_reply_templates.html): whether its whole message
 * is open, and its text with the values typed for its variables, which are
 * written {{1}} or {{name}}.
 */
window.inboxTemplate = function (body) {
  return {
    open: false,
    values: {},
    get preview() {
      return body.replace(/\{\{\s*(\w+)\s*\}\}/g, (variable, name) => this.values[name] || variable);
    },
  };
};

/**
 * The menu on a chat bubble (templates/inbox/partials/_chat_incoming.html).
 * The buttons carry the message in data-* attributes: its text never goes
 * into an Alpine expression.
 *
 * The chat scrolls inside its own area, which clips anything past its edges
 * and can be only a few lines tall, so the menu is placed against the window
 * instead (`place`): below its button, or above when the room below is short,
 * and never past the right edge. Scrolling, the chat or the page, closes it.
 */
window.inboxMessageMenu = function () {
  return {
    open: false,
    place: {},

    toggle(button) {
      this.open = !this.open;
      if (!this.open) return;
      const box = button.getBoundingClientRect();
      const above = window.innerHeight - box.bottom < 170;
      this.place = {
        left: Math.max(8, Math.min(box.left, window.innerWidth - 244)) + 'px',
        top: above ? 'auto' : (box.bottom + 4) + 'px',
        bottom: above ? (window.innerHeight - box.top + 4) + 'px' : 'auto',
      };
      window.addEventListener('scroll', () => { this.open = false; }, { once: true, capture: true });
      /* A click outside closes it, watched from the click after the one that
         opened it. The menu stays in the page while closed: its items ask for
         confirmation in a dialog, and the request leaves only after that
         dialog's click, which is outside the menu. */
      const root = button.closest('.chat-bubble-menu');
      setTimeout(() => {
        const outside = (event) => {
          if (root.contains(event.target)) return;
          this.open = false;
          document.removeEventListener('click', outside, true);
        };
        document.addEventListener('click', outside, true);
      }, 0);
    },

    quote(el) {
      this.$dispatch('inbox-quote', { id: el.dataset.id, name: el.dataset.name, text: el.dataset.text });
      this.open = false;
    },

    copy(el) {
      this.open = false;
      navigator.clipboard.writeText(el.dataset.text).then(() => {
        document.body.dispatchEvent(new CustomEvent('showToast', { detail: { tone: 'success', title: el.dataset.done } }));
      });
    },
  };
};

/**
 * The open entry (templates/inbox/partials/_message_panel.html): whether its
 * details column shows, how wide it is (dragged on its left edge) and which of
 * its tabs is up (_message_details.html). All are kept in this browser, since the panel is drawn again on every
 * change made in it. Unset, the column shows from 1536px up, where it fits
 * beside the list and the conversation.
 *
 * options: { tabs, tab, scope }. `tabs` are the tabs this entry has, `tab` the
 * one to start on when none was chosen, `scope` keeps the inbox's and the
 * funnel's choices apart.
 */
window.inboxPanel = function (options) {
  const openKey = 'inbox-details-open';
  const tabKey = options.scope + '-details-tab';
  const read = (key) => { try { return localStorage.getItem(key); } catch (e) { return null; } };
  const write = (key, value) => { try { localStorage.setItem(key, value); } catch (e) { /* private mode */ } };
  const widthKey = 'inbox-details-width';
  const stored = read(openKey);
  const chosen = read(tabKey);
  return {
    detailsOpen: stored === null ? window.matchMedia('(min-width: 1536px)').matches : stored === '1',
    tab: options.tabs.includes(chosen) ? chosen : options.tab,
    /* The column's width in pixels when the user dragged its left edge, else null for the standard one. */
    detailsWidth: parseInt(read(widthKey), 10) || null,
    detailsResizing: false,

    /* Between a column that still reads and one that leaves the conversation at least as much room. */
    fitDetailsWidth(width) {
      const room = this.$root.getBoundingClientRect().width;
      return Math.round(Math.max(240, Math.min(width, 560, room - 320)));
    },

    setDetailsWidth(width) {
      this.detailsWidth = width === null ? null : this.fitDetailsWidth(width);
      try {
        if (this.detailsWidth === null) localStorage.removeItem(widthKey);
        else localStorage.setItem(widthKey, this.detailsWidth);
      } catch (e) { /* private mode */ }
    },

    nudgeDetailsWidth(delta) {
      this.setDetailsWidth(this.$refs.details.getBoundingClientRect().width + delta);
    },

    /* Dragging the column's left edge: it ends at the panel's right, so its width is the distance to the pointer. */
    startDetailsResize(event) {
      if (event.button !== undefined && event.button !== 0) return;
      event.preventDefault();
      const handle = event.currentTarget;
      const right = this.$root.getBoundingClientRect().right;
      handle.setPointerCapture(event.pointerId);
      this.detailsResizing = true;
      const move = (e) => { this.detailsWidth = this.fitDetailsWidth(right - e.clientX); };
      const stop = () => {
        handle.removeEventListener('pointermove', move);
        handle.removeEventListener('pointerup', stop);
        handle.removeEventListener('pointercancel', stop);
        this.detailsResizing = false;
        this.setDetailsWidth(this.detailsWidth);
      };
      handle.addEventListener('pointermove', move);
      handle.addEventListener('pointerup', stop);
      handle.addEventListener('pointercancel', stop);
    },

    toggleDetails(open) {
      this.detailsOpen = open === undefined ? !this.detailsOpen : open;
      write(openKey, this.detailsOpen ? '1' : '0');
    },

    showTab(name) {
      this.tab = name;
      write(tabKey, name);
      if (!this.detailsOpen) this.toggleDetails(true);
    },
  };
};
