// Executed as a classic script in an isolated frame, after the packaged Odoo assets.
(() => {
    let port, sequence, app, environment, picked, interactive, mode, failedSequence;
    let pending = Promise.resolve();
    let targets = [], notebookPages = {};
    const container = document.getElementById("view");
    const visualEditor = !!document.getElementById("code-agent-design-style");
    const modules = () => window.odoo?.loader?.modules;
    function use(name) {
        const module = modules()?.get(name) || window.PlotlineOdooLoad?.(name);
        if (!module) throw new Error("缺少本地运行组件 " + name);
        return module;
    }
    function describe(error) {
        const seen = new Set();
        const parts = [];
        for (let item = error; item && !seen.has(item); item = item.cause) {
            seen.add(item);
            if (item.message) parts.push(item.message);
        }
        return (parts.join(" · ") || (typeof error === "string" && error) || "本地渲染器未能启动。").slice(0, 1000);
    }
    function reportFailure(error, current) {
        if (!port || current !== sequence || failedSequence === current) return;
        failedSequence = current;
        targets = [];
        document.dispatchEvent(new Event("plotline-native-rendered"));
        port.postMessage({ type: "error", sequence: current, message: describe(error) });
    }
    window.addEventListener("error", event => {
        if (event.error) reportFailure(event.error, sequence);
    });
    window.addEventListener("unhandledrejection", event => reportFailure(event.reason, sequence));

    // Odoo web_read returns structured relational values according to the RPC specification.
    // The mock has only the fixture delivered with this view; there is no transport.
    function fixtureOrm(native) {
        const rows = model => native.records[model] || [];
        function project(model, row, spec = {}) {
            const result = { id: row.id };
            for (const [key, request] of Object.entries(spec)) {
                const field = native.fields[model]?.[key];
                const value = row[key] ?? false;
                const related = field?.relation;
                const byId = id => rows(related).find(record => record.id === id);
                if (field?.type === "many2one" && value) {
                    const mate = byId(value) || { id: value, display_name: String(value) };
                    result[key] = request.fields ? project(related, mate, request.fields) : value;
                } else if (["one2many", "many2many"].includes(field?.type)) {
                    const ids = Array.isArray(value) ? value : [];
                    result[key] = request.fields
                        ? ids.map(byId).filter(Boolean).map(item => project(related, item, request.fields))
                        : ids;
                } else {
                    result[key] = value;
                }
            }
            return result;
        }
        return {
            cache() { return this; },
            async webRead(model, ids, { specification }) {
                return ids.flatMap(id => rows(model).filter(row => row.id === id).map(row => project(model, row, specification)));
            },
            async webSearchRead(model, domain, { specification, offset = 0, limit = 80 }) {
                return { length: rows(model).length, records: rows(model).slice(offset, offset + limit).map(row => project(model, row, specification)) };
            },
            async searchRead(model, domain, fields) {
                return rows(model).map(row => project(model, row, Object.fromEntries(fields.map(name => [name, {}]))));
            },
            async searchCount(model) { return rows(model).length; },
            async call(model, method, args = [], kwargs = {}) {
                if (method === "name_search") return rows(model).map(row => [row.id, row.display_name]);
                if (method === "web_name_search") return rows(model).map(row => ({ id: row.id, display_name: row.display_name }));
                if (method === "web_read") return this.webRead(model, args[0], kwargs);
                throw new Error("本地视图没有模拟此操作：" + model + "." + method);
            },
        };
    }
    function installFixtureRpc(native) {
        const currencies = use("@web/core/currency").currencies;
        const currencyRecords = native.records["res.currency"] || [];
        for (const row of currencyRecords) {
            currencies[row.id] = {
                symbol: row.symbol || "¥", position: row.position === "after" ? "after" : "before",
                digits: [69, Number.isInteger(row.decimal_places) ? row.decimal_places : 2],
            };
        }
        // Odoo also uses direct RPC outside its ORM (notably for monetary aggregates).
        // Use the same replaceable transport as its tests. No route is forwarded.
        use("@web/core/network/rpc").rpc._rpc = async (url, params = {}) => {
            if (url === "/web/dataset/call_kw/res.currency/read" && params.method === "read") {
                return (params.args?.[0] || []).map(id => ({ id, inverse_rate: 1 }));
            }
            throw new Error("本地视图没有模拟此请求：" + url);
        };
    }
    function localTemplate(name) {
        const template = use("@web/core/templates").getTemplate(name);
        if (!template || !["mail.Avatar", "web.Many2OneAvatarField"].includes(name)) return template;
        const clone = template.cloneNode(true);
        const packageUrl = document.querySelector('link[rel="stylesheet"]').href;
        for (const img of clone.querySelectorAll('img[t-attf-src*="/avatar_"]')) {
            img.removeAttribute("t-attf-src");
            img.setAttribute("src", new URL("avatar.png", packageUrl).href);
        }
        return clone;
    }

    function prepareArch(native, nodes, edits) {
        const root = new DOMParser().parseFromString(native.arch, "application/xml").documentElement;
        if (!["form", "list"].includes(root.localName)) throw new Error("此文件缺少有效的表单或列表视图。");
        for (const el of [root, ...root.querySelectorAll("*")]) {
            if (["script", "iframe", "object", "embed", "link", "base", "meta", "style", "foreignobject"].includes(el.localName.toLowerCase()))
                throw new Error("视图含有无法在本地画布执行的元素 " + el.localName);
            for (const attr of [...el.attributes]) {
                if (/^on/i.test(attr.name) || /^t-(?:on|js|call|component|out|raw|set|att)/i.test(attr.name))
                    throw new Error("视图含有需要项目运行环境的指令 " + attr.name);
                if (/^(href|src|srcset|action|formaction|xlink:href)$/i.test(attr.name)) el.removeAttribute(attr.name);
            }
        }
        const ids = new Map(), items = [];
        for (const [id, ref] of Object.entries(native.sourceMap || {})) {
            let el = root;
            for (const index of ref.path) el = el?.children[index];
            if (!el || el.localName !== ref.tag || (ref.name && el.getAttribute("name") !== ref.name)) continue;
            const marker = "pl-node-" + items.length;
            const item = { id, el, marker };
            el.classList.add(marker);
            ids.set(id, item);
            items.push(item);
        }
        const siblings = new Map();
        function indexTree(list) {
            for (const node of list) {
                if (node.nodeId && node.moveGroup) siblings.set(node.nodeId, { node, list });
                if (node.children) indexTree(node.children);
            }
        }
        indexTree(nodes);
        for (const edit of edits) {
            const el = ids.get(edit.node_id)?.el;
            if (!el) continue;
            if (typeof edit.label === "string") {
                el.setAttribute("string", edit.label);
                continue;
            }
            const group = siblings.get(edit.node_id);
            if (!group) continue;
            const members = group.list.filter(node => node.moveGroup === group.node.moveGroup);
            const other = members[members.indexOf(group.node) + (edit.move === "up" ? -1 : 1)];
            const neighbor = ids.get(other?.nodeId)?.el;
            if (!neighbor || neighbor.parentElement !== el.parentElement) continue;
            const holder = root.ownerDocument.createComment("move");
            neighbor.replaceWith(holder);
            el.replaceWith(neighbor);
            holder.replaceWith(el);
            const from = group.list.indexOf(group.node), to = group.list.indexOf(other);
            group.list[from] = other;
            group.list[to] = group.node;
        }
        return { root, items };
    }

    function identify(element) {
        const label = element.closest("label[for]");
        if (label) {
            const ownField = targets.find(item => item.el.getAttribute("field_id") === label.htmlFor);
            if (ownField) return ownField;
        }
        for (let el = element; el && el !== container; el = el.parentElement) {
            const marker = [...el.classList].find(value => /^pl-node-\d+$/.test(value));
            if (marker) return targets.find(item => item.marker === marker);
            if (el.matches("th[data-name], td[name], .o_field_widget[name], button[name], a.nav-link")) {
                const name = el.dataset.name || el.getAttribute("name");
                const kind = el.matches("button") ? "button" : el.matches("a.nav-link") ? "page" : "field";
                let candidates = targets;
                const listCell = el.matches("th[data-name], td[name]");
                if (listCell) {
                    const cell = el.matches("td") ? el : el.closest("table")?.querySelector("tr.o_data_row")?.cells[el.cellIndex];
                    const token = cell && [...cell.classList].find(c => /^pl-node-\d+$/.test(c));
                    const match = token && targets.find(item => item.marker === token);
                    if (match && match.el.getAttribute("name") === name) return match;
                    const owner = el.closest(".o_field_widget");
                    const relation = owner && targets.find(item => owner.classList.contains(item.marker));
                    candidates = candidates.filter(item => item.el.closest("list")?.parentElement === (relation?.el || null));
                }
                const matching = candidates.filter(item => item.el.tagName === kind && (name
                    ? item.el.getAttribute("name") === name : item.el.getAttribute("string") === el.textContent.trim()));
                if (matching.length === 1) return matching[0];
                // External subview columns belong to a different XML document.
                if (listCell) return null;
            }
        }
        return null;
    }
    function highlight() {
        if (visualEditor) return;
        for (const el of container.querySelectorAll(".pl-picked")) el.classList.remove("pl-picked");
        const item = targets.find(entry => entry.id === picked);
        if (!item) return;
        const marked = container.querySelectorAll("." + item.marker);
        for (const el of marked) el.classList.add("pl-picked");
        if (!marked.length) {
            for (const el of container.querySelectorAll("th[data-name], button[name], label[for], a.nav-link")) {
                if (identify(el) === item) el.classList.add("pl-picked");
            }
        }
    }
    document.addEventListener("plotline-design-picked", event => {
        if (!interactive || !port) return;
        const item = event.detail instanceof Element && identify(event.detail);
        const id = item?.id || "";
        if (picked !== id) {
            picked = id;
            port.postMessage({ type: "pick", id, sequence });
        }
    });
    document.addEventListener("click", event => {
        if (visualEditor && mode === "edit") return;
        const el = event.target instanceof Element ? event.target : null;
        const item = el && identify(el);
        if (interactive && item) {
            picked = item.id;
            highlight();
            port.postMessage({ type: "pick", id: picked, sequence });
        }
        if (el?.closest(".o_notebook_headers .nav-link")) return;
        event.preventDefault();
        event.stopImmediatePropagation();
    }, true);
    for (const type of ["submit", "auxclick", "dragstart"]) {
        document.addEventListener(type, event => { event.preventDefault(); event.stopImmediatePropagation(); }, true);
    }
    async function initialize() {
        const translation = use("@web/core/l10n/translation");
        Object.assign(translation.translatedTerms, window.PlotlineOdooChinese);
        for (const terms of Object.values(window.PlotlineOdooChinese || {})) Object.assign(translation.translatedTermsGlobal, terms);
        translation.translatedTerms[translation.translationLoaded] = true;
        const env = use("@web/env").makeEnv();
        env.config = { viewId: 1, actionId: 1, breadcrumbs: [], getDisplayName: () => "" };
        env.services.action = { doAction: async () => {}, switchView: async () => {} };
        env.services.dialog = { add: () => () => {} };
        env.services.notification = { add: () => () => {} };
        env.services.command = { add: () => () => {} };
        env.services["mail.popout"] = { externalWindow: null };
        env.services["mail.attachment_upload"] = {};
        for (const path of ["overlay/overlay", "ui/ui", "hotkeys/hotkey", "popover/popover", "bottom_sheet/bottom_sheet", "tooltip/tooltip", "datetime/datetimepicker"]) {
            use("@web/core/" + path + "_service");
        }
        const registry = use("@web/core/registry").registry.category("services");
        async function start(name) {
            if (name in env.services) return env.services[name];
            const service = registry.get(name);
            const deps = {};
            for (const dep of service.dependencies || []) deps[dep] = await start(dep);
            return env.services[name] = await service.start(env, deps);
        }
        for (const name of ["ui", "hotkey", "popover", "bottom_sheet", "tooltip", "datetime_picker"]) {
            if (registry.contains(name)) await start(name);
        }
        Object.assign(use("@web/core/l10n/localization").localization, {
            code: "zh_CN", dateFormat: "yyyy-MM-dd", dateTimeFormat: "yyyy-MM-dd HH:mm:ss", timeFormat: "HH:mm:ss",
            shortTimeFormat: "HH:mm", direction: "ltr", decimalPoint: ".", thousandsSep: ",", grouping: [3, 0],
            weekStart: 1, multiLang: false,
        });
        env.bus.trigger("SERVICES-LOADED");
        return env;
    }
    async function render(payload, current) {
        const { native, edits, nodes } = payload;
        if (!environment) environment = initialize();
        const env = await environment;
        if (sequence !== current) return;
        const warnings = [];
        const { root, items } = prepareArch(native, nodes, edits);
        installFixtureRpc(native);
        if (root.querySelector("chatter")) {
            window.plotlinePrepareChatter(env, native, use);

        }
        const models = Object.fromEntries(Object.entries(native.fields).map(([name, fields]) => [name, { fields }]));
        models[native.model].has_activities = !!native.hasActivities;
        const viewRegistry = use("@web/core/registry").registry.category("views");
        const jsClass = root.getAttribute("js_class");
        if (jsClass && !viewRegistry.contains(jsClass)) throw new Error("未安装此视图使用的前端组件：" + jsClass);
        const view = viewRegistry.get(jsClass || native.kind);
        const widgets = use("@web/core/registry").registry.category("fields");
        for (const el of root.querySelectorAll("field[widget]")) {
            const widget = el.getAttribute("widget");
            const scope = el.closest("list, form")?.tagName || native.kind;
            if (![widget, scope + "." + widget, jsClass + "." + widget].some(key => widgets.contains(key))) {
                const note = "组件 " + widget + " 尚未包含在本地运行包中，此处使用原生字段的默认显示。";
                if (!warnings.includes(note)) warnings.push(note);
            }
        }
        const archInfo = new view.ArchParser().parse(root, models, native.model);
        env.services.view = await window.plotlinePrepareSubviews(native, archInfo, models, use, warnings, env.isSmall);
        const { activeFields, fields } = use("@web/model/relational_model/utils").extractFieldsFromArchInfo(archInfo, native.fields[native.model]);
        const isForm = native.kind === "form";
        const resIds = (native.records[native.model] || []).map(row => row.id);
        if (isForm && !resIds.length) throw new Error("此视图缺少本地模拟记录。");
        const config = { resModel: native.model, fields, activeFields, isMonoRecord: isForm, context: { lang: "zh_CN", uid: 1 }, mode: "readonly" };
        if (isForm) Object.assign(config, { resId: resIds[0], resIds });
        env.services.orm = fixtureOrm(native);
        const model = new view.Model(env, { config }, env.services);
        await model.load({ domain: [], groupBy: [], orderBy: [] });
        model.whenReady.resolve();
        if (sequence !== current) return;
        const scrollContainers = ".o_content, .o_form_renderer, .o_form_sheet_bg, .o_list_renderer, .o-mail-Form-chatter";
        const scroll = [...container.querySelectorAll(scrollContainers)].map(el => [el.scrollLeft, el.scrollTop]);
        const documentScroll = [window.scrollX, window.scrollY];
        document.dispatchEvent(new Event("plotline-native-remount"));
        app?.destroy();
        container.replaceChildren();
        container.className = (isForm ? "o_form_view" : "o_list_view") + " o_view_controller o_action o_action_delegate_scroll";
        if (/^pl-view-[a-f0-9]{16}$/.test(payload.scopeClass)) container.classList.add(payload.scopeClass);
        const mountPoint = document.createElement("div");
        mountPoint.className = "o_content h-100";
        container.appendChild(mountPoint);
        document.getElementById("project-styles").textContent = (native.projectStyles || []).map(sheet => sheet.css).join("\n");
        const props = isForm
            ? { archInfo, record: model.root, Compiler: view.Compiler, readonly: true, activeNotebookPages: notebookPages,
                onNotebookPageChange: (index, id) => { notebookPages[index] = id; }, saveRecord: async () => false }
            : { archInfo, list: model.root, readonly: true, activeActions: archInfo.activeActions, openRecord: () => {}, allowSelectors: true };
        app = await use("@web/env").mountComponent(view.Renderer, mountPoint, { env, props, getTemplate: localTemplate });
        if (sequence !== current || failedSequence === current) return;
        container.querySelectorAll(scrollContainers).forEach((el, index) => {
            if (scroll[index]) el.scrollTo(...scroll[index]);
        });
        window.scrollTo(...documentScroll);
        if (root.querySelector("chatter") && !env.services["mail.store"]) warnings.push("消息记录与附件需协作服务，本地预览未载入。");
        targets = items;
        highlight();
        document.dispatchEvent(new Event("plotline-native-rendered"));
        port.postMessage({ type: "rendered", sequence: current, warnings });
    }
    function scrollContent({ x, y, deltaX, deltaY }) {
        if (mode !== "edit" || ![x, y, deltaX, deltaY].every(Number.isFinite)) return;
        const target = document.elementsFromPoint(x, y).find(element => container.contains(element));
        for (let element = target; element && container.contains(element) && (deltaX || deltaY); element = element.parentElement) {
            const styles = getComputedStyle(element);
            const dx = element.scrollWidth > element.clientWidth && /^(auto|scroll|overlay)$/.test(styles.overflowX) ? deltaX : 0;
            const dy = element.scrollHeight > element.clientHeight && /^(auto|scroll|overlay)$/.test(styles.overflowY) ? deltaY : 0;
            if (!dx && !dy) continue;
            const { scrollLeft, scrollTop } = element;
            element.scrollBy({ left: dx, top: dy, behavior: "instant" });
            deltaX -= element.scrollLeft - scrollLeft;
            deltaY -= element.scrollTop - scrollTop;
        }
    }
    window.addEventListener("message", event => {
        if (event.source !== parent || event.data?.type !== "plotline-odoo-connect" || !event.ports[0] || port) return;
        port = event.ports[0];
        port.onmessage = ({data}) => {
            if (data.type === "scroll" && data.sequence === sequence) {
                scrollContent(data);
            } else if (data.type === "select") {
                picked = data.picked;
                interactive = data.interactive;
                mode = data.mode;
                highlight();
            } else if (data.type === "render") {
                sequence = data.sequence;
                picked = data.payload.picked;
                interactive = data.payload.interactive;
                mode = data.payload.mode;
                pending = pending.then(() => sequence === data.sequence && render(data.payload, data.sequence)).catch(error => {
                    if (sequence !== data.sequence) return;
                    reportFailure(error, data.sequence);
                    try { app?.destroy(); } finally {
                        app = null;
                        container.replaceChildren();
                    }
                });
            }
        };
    });
})();
