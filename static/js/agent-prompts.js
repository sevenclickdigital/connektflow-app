/*
 * The request builder (templates/components/_agent_prompt_builder.html,
 * `agentPromptBuilder`): the person picks one of the ready-made requests for
 * their AI agent, fills in its blanks (brand, networks, and the ones the
 * request names) and copies the finished text.
 *
 * The element names in `data-source` the id of the JSON it reads
 * (apps.onboarding.agent_prompts.builder): the requests, each already split at
 * its blanks, the brands with their connected networks, the coming months,
 * and the words used for a blank left empty. Every text shown comes from that JSON or from the
 * template.
 */
(function () {
    'use strict';

    document.addEventListener('alpine:init', function () {
        window.Alpine.data('agentPromptBuilder', function () {
            return {
                prompts: [],
                brands: [],
                months: [],
                labels: {},
                promptId: null,
                brandIndex: 0,
                // The networks ticked, by name; none ticked means every connected one.
                networks: [],
                month: '',
                // What was filled in, by blank: kept when the person moves between requests.
                values: {},
                copied: false,

                init: function () {
                    var data = JSON.parse(document.getElementById(this.$el.dataset.source).textContent);
                    this.prompts = data.prompts;
                    this.brands = data.brands;
                    this.months = data.months;
                    // A plan is usually for the month ahead.
                    this.month = this.months[1] || '';
                    this.labels = data.labels;
                    if (this.prompts.length) this.choose(this.prompts[0]);
                },

                // The requests under their headings, in the order they came.
                get groups() {
                    var groups = [];
                    this.prompts.forEach(function (prompt) {
                        var last = groups[groups.length - 1];
                        if (!last || last.category !== prompt.category) {
                            last = { category: prompt.category, prompts: [] };
                            groups.push(last);
                        }
                        last.prompts.push(prompt);
                    });
                    return groups;
                },

                get prompt() {
                    var id = this.promptId;
                    return this.prompts.find(function (prompt) { return prompt.id === id; }) || null;
                },

                get brand() {
                    return this.brands[this.brandIndex] || null;
                },

                // Whether the open request has a blank of that kind ('brand', 'networks' or 'month').
                asks: function (blank) {
                    return !!this.prompt && this.prompt.parts.some(function (part) { return part.blank === blank; });
                },

                choose: function (prompt) {
                    var values = this.values;
                    this.promptId = prompt.id;
                    prompt.fields.forEach(function (field) {
                        if (values[field.key] === undefined) values[field.key] = field.kind === 'choice' ? field.options[0] : '';
                    });
                    this.copied = false;
                },

                pickBrand: function (index) {
                    this.brandIndex = Number(index);
                    this.networks = [];
                },

                toggleNetwork: function (name) {
                    var at = this.networks.indexOf(name);
                    if (at === -1) this.networks.push(name); else this.networks.splice(at, 1);
                },

                filled: function (blank) {
                    if (blank === 'brand') return this.brand ? this.brand.name : this.labels.brand;
                    if (blank === 'networks') return this.networks.length ? this.networks.join(', ') : this.labels.all_networks;
                    if (blank === 'month') return this.month;
                    var value = (this.values[blank] || '').trim();
                    if (value) return value;
                    var field = this.prompt.fields.find(function (item) { return item.key === blank; });
                    return '[' + (field ? field.label : '') + ']';
                },

                // The request as it will be copied.
                get text() {
                    var self = this;
                    if (!this.prompt) return '';
                    return this.prompt.parts.map(function (part) {
                        return part.blank ? self.filled(part.blank) : part.text;
                    }).join('');
                },

                copy: function () {
                    var self = this;
                    navigator.clipboard.writeText(this.text).then(function () {
                        self.copied = true;
                        setTimeout(function () { self.copied = false; }, 2000);
                    });
                },
            };
        });
    });
})();
