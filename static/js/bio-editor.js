/*
 * The link-in-bio screens: the editor (templates/bio/editor.html, `bioEditor`)
 * and the statistics screen with the page's address (templates/bio/overview.html,
 * `bioOverview`).
 *
 * In the editor nothing has a save button: each change is sent a moment after the person
 * stops typing, and the preview (the real page, in a frame of this same
 * origin) is reloaded once the server has it. Every text shown comes from the
 * template, translated, through the `bio-labels` JSON.
 */
(function () {
    'use strict';

    var SAVE_DELAY_MS = 500;

    function readJson(id) {
        return JSON.parse(document.getElementById(id).textContent);
    }

    function csrfToken() {
        var input = document.querySelector('[name=csrfmiddlewaretoken]');
        return input ? input.value : '';
    }

    function send(url, body) {
        var options = { method: 'POST', headers: { 'X-CSRFToken': csrfToken() }, credentials: 'same-origin' };
        if (body instanceof FormData) {
            options.body = body;
        } else {
            options.headers['Content-Type'] = 'application/json';
            options.body = JSON.stringify(body || {});
        }
        return fetch(url, options).then(function (response) {
            return response.json().catch(function () { return {}; }).then(function (data) {
                if (!response.ok) throw new Error(data.error || '');
                return data;
            });
        });
    }

    document.addEventListener('alpine:init', function () {
        window.Alpine.data('bioEditor', function () {
            var config = readJson('bio-config');
            var labels = readJson('bio-labels');

            return {
                page: config.page,
                blocks: config.blocks,
                stats: config.stats,
                templates: config.templates,
                fontGroups: config.font_groups,
                // The part of the Appearance panel that is open; one at a time.
                appearancePart: 'theme',
                surfaces: config.surfaces,
                radius: config.radius,
                spacing: config.spacing,
                imageSliders: config.image_sliders,
                motionStyles: config.motion_styles,
                headerChoices: config.header_choices,
                backgroundChoices: config.background_choices,
                gradientPresets: config.gradient_presets,
                gradientOrigins: config.gradient_origins,
                networks: config.networks,
                limits: config.limits,
                blockTypes: config.block_types,
                layouts: config.layouts,

                // The ready-made structure waiting for the answer "keep or replace the page's blocks", or null.
                layoutChoice: null,

                // The gallery window (composer/partials/_media_picker_modal.html) and what it was opened for.
                showMediaPicker: false,
                pictureFor: null,

                // Which panel is open: null (the list), a fixed section's name, or a block's id.
                panel: null,
                device: 'desktop',
                addMenu: false,
                status: '',
                statusTone: 'idle',
                // The other tool's form address as the server kept it: empty while what was typed is not one.
                formAddress: config.page.header.subscribe_form.url,
                // The Google Analytics id as the server kept it: empty while what was typed is not one.
                analyticsId: config.page.seo.analytics,

                _pendingPage: null,
                _pendingBlocks: {},
                _timer: null,
                _saving: 0,
                _scrollY: 0,

                init: function () {
                    var self = this;
                    this.$refs.frame.addEventListener('load', function () { self.framed(); });
                    window.Sortable.create(this.$refs.blocks, {
                        draggable: '[data-block-row]',
                        handle: '[data-drag-handle]',
                        animation: 150,
                        onEnd: function (event) { self.dropped(event); },
                    });
                    window.addEventListener('beforeunload', function (event) {
                        if (self._timer || self._saving) event.preventDefault();
                    });
                },

                /* ----- panels ----- */

                open: function (panel) {
                    this.panel = panel;
                    this.addMenu = false;
                    this.mark();
                    if (panel === 'appearance') this.$nextTick(this.showLook.bind(this));
                },

                // The row of looks scrolls sideways: the one in use is brought into view.
                showLook: function () {
                    var row = this.$refs.looks;
                    var chosen = row.querySelector('[data-look="' + this.page.template + '"]');
                    if (chosen) row.scrollLeft += chosen.getBoundingClientRect().left - row.getBoundingClientRect().left - 12;
                },

                close: function () { this.open(null); },

                get current() {
                    var panel = this.panel;
                    return this.blocks.find(function (block) { return block.id === panel; }) || null;
                },

                kind: function (block) {
                    return this.blockTypes.find(function (item) { return item.key === block.type; }) || { fields: [] };
                },

                blockClicks: function (block) { return this.stats.block_clicks[block.id] || 0; },

                /* ----- preview ----- */

                framed: function () {
                    var self = this;
                    var frame = this.$refs.frame;
                    var inner = frame.contentDocument;
                    if (!inner) return;
                    frame.contentWindow.scrollTo(0, this._scrollY);
                    // A click in the preview opens what was clicked instead of following its link.
                    inner.addEventListener('click', function (event) {
                        event.preventDefault();
                        var section = event.target.closest('[data-bio-section]');
                        if (section) self.open(section.dataset.bioSection);
                    }, true);
                    this.mark();
                },

                mark: function () {
                    var inner = this.$refs.frame.contentDocument;
                    if (!inner) return;
                    var panel = this.panel;
                    inner.querySelectorAll('[data-bio-section]').forEach(function (section) {
                        section.classList.toggle('is-selected', section.dataset.bioSection === panel);
                    });
                },

                refresh: function () {
                    // A save can end after the editor was left: the frame is gone by then.
                    var frame = this.$refs.frame;
                    if (!frame || !frame.contentWindow) return;
                    this._scrollY = frame.contentWindow.scrollY || 0;
                    frame.contentWindow.location.reload();
                },

                /* ----- saving ----- */

                say: function (text, tone) {
                    this.status = text;
                    this.statusTone = tone || 'idle';
                },

                fail: function (error) {
                    var message = (error && error.message) || labels.error;
                    this.say(message, 'error');
                    document.body.dispatchEvent(new CustomEvent('showToast', { detail: { tone: 'error', title: message } }));
                },

                schedule: function () {
                    var self = this;
                    this.say(labels.saving, 'busy');
                    clearTimeout(this._timer);
                    this._timer = setTimeout(function () { self.flush(); }, SAVE_DELAY_MS);
                },

                flush: function () {
                    var self = this;
                    var requests = [];
                    var pagePatch = this._pendingPage;
                    var blockPatches = this._pendingBlocks;
                    this._pendingPage = null;
                    this._pendingBlocks = {};
                    this._timer = null;

                    if (pagePatch) {
                        requests.push(send(config.urls.save, pagePatch).then(function (data) { self.applied(data.page); }));
                    }
                    Object.keys(blockPatches).forEach(function (id) {
                        requests.push(send(config.urls.blocks + id + '/', blockPatches[id]).then(function (data) {
                            var block = self.blocks.find(function (item) { return item.id === id; });
                            if (block) block.title = data.block.title;
                        }));
                    });

                    this._saving += 1;
                    return Promise.all(requests).then(function () {
                        if (!self._timer) self.say(labels.saved, 'done');
                    }).catch(function (error) {
                        self.fail(error);
                    }).finally(function () {
                        self._saving -= 1;
                        self.refresh();
                    });
                },

                // What the server decides. The texts being typed stay as they are on screen.
                applied: function (saved) {
                    this.page.avatar_url = saved.avatar_url;
                    this.page.has_own_avatar = saved.has_own_avatar;
                    this.page.background_url = saved.background_url;
                    this.page.seo.favicon_url = saved.seo.favicon_url;
                    this.page.seo.image_url = saved.seo.image_url;
                    this.page.template = saved.template;
                    this.page.theme = saved.theme;
                    this.page.customized = saved.customized;
                    this.page.slug = saved.slug;
                    this.page.public_url = saved.public_url;
                    this.page.is_published = saved.is_published;
                    this.formAddress = saved.header.subscribe_form.url;
                    this.analyticsId = saved.seo.analytics;
                },

                savePage: function (patch) {
                    this._pendingPage = Object.assign(this._pendingPage || {}, patch);
                    this.schedule();
                },

                // One option of the top of the page (its picture's format, what it shows, whether it shows).
                setHeader: function (key, value) {
                    this.page.header[key] = value;
                    this.saveHeader();
                },

                // The top of the page as it is on screen: what its text fields hold goes along.
                saveHeader: function () {
                    this.savePage({ header: Object.assign({}, this.page.header) });
                },

                // What the other tool's form expects besides the name and the e-mail.
                addSubscribeExtra: function () {
                    this.page.header.subscribe_form.extra.push({ name: '', value: '' });
                },

                removeSubscribeExtra: function (index) {
                    this.page.header.subscribe_form.extra.splice(index, 1);
                    this.saveHeader();
                },

                saveTheme: function (key, value) {
                    this.page.theme[key] = value;
                    var pending = this._pendingPage || {};
                    pending.theme = Object.assign(pending.theme || {}, (function () { var p = {}; p[key] = value; return p; })());
                    this._pendingPage = pending;
                    this.schedule();
                },

                // A colour typed by hand is sent once it is a whole "#RRGGBB".
                isGradient: function () {
                    return this.page.theme.background === 'linear' || this.page.theme.background === 'radial';
                },

                // The gradient as the page draws it, for the sample in the panel.
                gradientCss: function () {
                    var theme = this.page.theme;
                    var colors = theme.page_color + ', ' + theme.page_color_2 + ')';
                    if (theme.background === 'radial') {
                        return 'radial-gradient(circle at ' + this.gradientOrigins[theme.background_position] + ', ' + colors;
                    }
                    return 'linear-gradient(' + theme.gradient_angle + 'deg, ' + colors;
                },

                // Both colours of the gradient at once: a suggestion picked, or the two swapped.
                setGradient: function (first, second) {
                    this.saveTheme('page_color', first);
                    this.saveTheme('page_color_2', second);
                },

                typeColor: function (key, text) {
                    var value = text.trim();
                    if (value.charAt(0) !== '#') value = '#' + value;
                    if (/^#[0-9A-Fa-f]{6}$/.test(value)) this.saveTheme(key, value.toUpperCase());
                },

                // A field offered only while another one holds a value (the second color of a gradient).
                fieldShown: function (block, field) {
                    return !field.when || block.settings[field.when.key] === field.when.value;
                },

                setField: function (block, field, value) {
                    var patch = {};
                    patch[field.key] = value;
                    block.settings[field.key] = value;
                    this.saveBlock(block, patch);
                },

                saveBlock: function (block, settingsPatch) {
                    var pending = this._pendingBlocks[block.id] || {};
                    pending.settings = Object.assign(pending.settings || {}, settingsPatch);
                    this._pendingBlocks[block.id] = pending;
                    this.schedule();
                },

                now: function (promise, done) {
                    var self = this;
                    this.say(labels.saving, 'busy');
                    this._saving += 1;
                    return promise.then(function (data) {
                        if (done) done(data);
                        self.say(labels.saved, 'done');
                        self.refresh();
                    }).catch(function (error) {
                        self.fail(error);
                    }).finally(function () {
                        self._saving -= 1;
                    });
                },

                /* ----- publishing ----- */

                publish: function (value) {
                    var self = this;
                    this.now(send(config.urls.save, { is_published: value }), function (data) { self.applied(data.page); });
                },

                /* ----- template and look ----- */

                pickTemplate: function (key, button) {
                    var self = this;
                    var apply = function () {
                        self.now(send(config.urls.save, { template: key }), function (data) { self.applied(data.page); });
                    };
                    if (key === this.page.template && !this.page.customized) return;
                    if (!this.page.customized) return apply();
                    window.dispatchEvent(new CustomEvent('app-confirm', {
                        detail: { el: button, question: labels.confirm_template, proceed: apply },
                    }));
                },

                resetTheme: function () {
                    var self = this;
                    this.now(send(config.urls.save, { reset_theme: true }), function (data) { self.applied(data.page); });
                },

                /* ----- picture ----- */

                // Opens the gallery for the page's picture ({ avatar: true }) or a block's
                // ({ block, item }, where item names the block's place for it or a gallery picture).
                choosePicture: function (target) {
                    this.pictureFor = target;
                    this.showMediaPicker = true;
                },

                // What the gallery window hands over: the files chosen or sent there.
                picturePicked: function (assets) {
                    var self = this;
                    var target = this.pictureFor;
                    this.pictureFor = null;
                    this.showMediaPicker = false;
                    if (!target || !assets.length) return;
                    if (target.background) return this.setBackgroundImage(assets[0].asset_id);
                    if (target.seo) return this.setSeoPicture(target.seo, assets[0].asset_id);
                    var form = new FormData();
                    if (target.avatar) {
                        form.append('asset', assets[0].asset_id);
                        this.now(send(config.urls.avatar, form), function (data) { self.applied(data.page); });
                        return;
                    }
                    assets.forEach(function (asset) { form.append('asset', asset.asset_id); });
                    form.append('item', target.item);
                    this.now(send(config.urls.blocks + target.block.id + '/image/', form), function (data) { self.pictured(target.block, data.block); });
                },

                // The picture behind the page: a gallery file's id, or '' to take it away.
                setBackgroundImage: function (assetId) {
                    var self = this;
                    this.now(send(config.urls.save, { theme: { page_image: assetId } }), function (data) { self.applied(data.page); });
                },

                // A text of the SEO panel, sent as it is typed.
                saveSeo: function (key) {
                    var pending = this._pendingPage || {};
                    pending.seo = Object.assign(pending.seo || {}, (function (page) { var p = {}; p[key] = page.seo[key]; return p; })(this.page));
                    this._pendingPage = pending;
                    this.schedule();
                },

                // The tab's icon or the picture of a shared link: a gallery file's id, or '' to take it away.
                setSeoPicture: function (key, assetId) {
                    var self = this;
                    var patch = {};
                    patch[key] = assetId;
                    this.now(send(config.urls.save, { seo: patch }), function (data) { self.applied(data.page); });
                },

                removeAvatar: function () {
                    var self = this;
                    var form = new FormData();
                    form.append('remove', '1');
                    this.now(send(config.urls.avatar, form), function (data) { self.applied(data.page); });
                },

                // A page that already has blocks is asked first whether they stay (the window sets `replace`).
                applyLayout: function (key) {
                    if (this.blocks.length) this.layoutChoice = key;
                    else this.useLayout(key, false);
                },

                useLayout: function (key, replace) {
                    var self = this;
                    this.layoutChoice = null;
                    this.now(send(config.urls.layout, { key: key, replace: replace }), function (data) {
                        self.blocks = replace ? data.blocks : self.blocks.concat(data.blocks);
                        self.close();
                    });
                },

                /* ----- a block's pictures ----- */

                // What the server keeps for the block after a picture changed: its files and where to see them.
                pictured: function (block, saved) {
                    block.images = saved.images;
                    this.kind(block).fields.forEach(function (field) {
                        if (field.kind === 'picture') block.settings[field.key] = saved.settings[field.key];
                    });
                    if (this.kind(block).items === 'gallery') block.settings.items = saved.settings.items;
                },

                removeImage: function (block, place) {
                    var self = this;
                    var form = new FormData();
                    form.append('remove', '1');
                    form.append('item', place);
                    this.now(send(config.urls.blocks + block.id + '/image/', form), function (data) { self.pictured(block, data.block); });
                },

                /* ----- blocks ----- */

                addBlock: function (type) {
                    var self = this;
                    this.addMenu = false;
                    this.now(send(config.urls.blocks, { type: type }), function (data) {
                        self.blocks.push(data.block);
                        self.open(data.block.id);
                    });
                },

                toggleBlock: function (block) {
                    block.is_enabled = !block.is_enabled;
                    this.now(send(config.urls.blocks + block.id + '/', { is_enabled: block.is_enabled }));
                },

                removeBlock: function (block, button) {
                    var self = this;
                    window.dispatchEvent(new CustomEvent('app-confirm', {
                        detail: {
                            el: button,
                            question: labels.confirm_remove,
                            proceed: function () {
                                self.now(send(config.urls.blocks + block.id + '/delete/'), function () {
                                    self.blocks = self.blocks.filter(function (item) { return item.id !== block.id; });
                                    if (self.panel === block.id) self.panel = null;
                                });
                            },
                        },
                    }));
                },

                // Sortable has already moved the row. It is put back, and the list is
                // reordered instead, so the rows on screen stay the ones Alpine drew.
                dropped: function (event) {
                    var from = event.oldDraggableIndex;
                    var to = event.newDraggableIndex;
                    if (from === to) return;
                    var parent = event.from;
                    parent.removeChild(event.item);
                    var rows = parent.querySelectorAll('[data-block-row]');
                    parent.insertBefore(event.item, rows[from] || null);

                    var moved = this.blocks.splice(from, 1)[0];
                    this.blocks.splice(to, 0, moved);
                    this.now(send(config.urls.order, { ids: this.blocks.map(function (block) { return block.id; }) }));
                },

                /* ----- the list a block keeps: networks, questions, pictures ----- */

                network: function (key) {
                    return this.networks.find(function (item) { return item.key === key; }) || {};
                },

                freeNetworks: function (block) {
                    var used = block.settings.items.map(function (item) { return item.network; });
                    return this.networks.filter(function (item) { return used.indexOf(item.key) === -1; });
                },

                saveItems: function (block) {
                    this.saveBlock(block, { items: block.settings.items });
                },

                addNetwork: function (block, select) {
                    if (!select.value) return;
                    block.settings.items.push({ network: select.value, value: '' });
                    select.value = '';
                    this.saveItems(block);
                },

                addFaq: function (block) {
                    block.settings.items.push({ question: '', answer: '' });
                    this.saveItems(block);
                },

                removeItem: function (block, index) {
                    block.settings.items.splice(index, 1);
                    this.saveItems(block);
                },

                moveItem: function (block, index, step) {
                    var items = block.settings.items;
                    var target = index + step;
                    if (target < 0 || target >= items.length) return;
                    items.splice(target, 0, items.splice(index, 1)[0]);
                    this.saveItems(block);
                },
            };
        });

        // The statistics screen: the page's address, its publishing and the chart of each day.
        window.Alpine.data('bioOverview', function () {
            var config = readJson('bio-address');
            var labels = readJson('bio-labels');

            return {
                page: config.page,
                slugDraft: config.page.slug,
                slugError: '',
                publishError: '',
                // The dialog of "Edit link".
                editingLink: false,
                copied: false,
                busy: false,

                init: function () {
                    this.draw();
                },

                // What a save answers with: the address and whether the page is public.
                applied: function (saved) {
                    this.page.slug = saved.slug;
                    this.page.public_url = saved.public_url;
                    this.page.is_published = saved.is_published;
                },

                openLink: function () {
                    var self = this;
                    this.slugDraft = this.page.slug;
                    this.slugError = '';
                    this.editingLink = true;
                    this.$nextTick(function () { self.$refs.slug.focus(); });
                },

                saveSlug: function () {
                    var self = this;
                    if (this.busy || this.slugDraft === this.page.slug) return;
                    this.slugError = '';
                    this.busy = true;
                    send(config.save_url, { slug: this.slugDraft }).then(function (data) {
                        self.applied(data.page);
                        self.editingLink = false;
                    }).catch(function (error) {
                        self.slugError = error.message || labels.error;
                    }).then(function () { self.busy = false; });
                },

                publish: function (value) {
                    var self = this;
                    this.publishError = '';
                    send(config.save_url, { is_published: value }).then(function (data) {
                        self.applied(data.page);
                    }).catch(function (error) {
                        self.publishError = error.message || labels.error;
                    });
                },

                copy: function () {
                    var self = this;
                    navigator.clipboard.writeText(this.page.public_url).then(function () {
                        self.copied = true;
                        setTimeout(function () { self.copied = false; }, 2000);
                    });
                },

                // Visits and clicks of each day, as the other charts of the app are drawn.
                draw: function () {
                    var canvas = this.$refs.chart;
                    if (!canvas || typeof window.Chart === 'undefined') return;
                    var css = getComputedStyle(document.documentElement);
                    var lang = document.documentElement.lang || undefined;
                    var line = function (label, data, token) {
                        var color = css.getPropertyValue(token).trim();
                        return { label: label, data: data, borderColor: color, backgroundColor: color, tension: 0.32, pointRadius: 0, pointHoverRadius: 4, borderWidth: 2 };
                    };
                    new window.Chart(canvas.getContext('2d'), {
                        type: 'line',
                        data: {
                            labels: config.series.days.map(function (day) {
                                return new Date(day + 'T00:00:00').toLocaleDateString(lang, { day: '2-digit', month: '2-digit' });
                            }),
                            datasets: [line(labels.visits, config.series.views, '--brand-700'), line(labels.clicks, config.series.clicks, '--brand-400')],
                        },
                        options: {
                            responsive: true,
                            maintainAspectRatio: false,
                            interaction: { mode: 'index', intersect: false },
                            plugins: { legend: { display: false } },
                            scales: {
                                x: { grid: { display: false }, ticks: { maxTicksLimit: 8, color: '#64748B' } },
                                y: { beginAtZero: true, grid: { color: '#F5F3FF' }, ticks: { precision: 0, color: '#64748B' } },
                            },
                        },
                    });
                },
            };
        });
    });
})();
