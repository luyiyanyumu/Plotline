// The desktop canvas mounts individual views. It never starts Odoo's web client,
// bus worker, HTTP services or session bootstrap.
(() => {
    const { loader } = odoo;
    const loading = new Set();
    function load(name) {
        if (loader.modules.has(name)) return loader.modules.get(name);
        const factory = loader.factories.get(name);
        if (!factory) throw new Error("Missing Odoo preview module " + name);
        if (loading.has(name)) throw new Error("Circular Odoo preview dependency " + name);
        loading.add(name);
        try {
            for (const dependency of factory.deps) load(dependency);
            return loader.startModule(name);
        } finally {
            loading.delete(name);
        }
    }
    odoo.define = loader.define.bind(loader);
    globalThis.PlotlineOdooLoad = load;

    // The sandbox has an opaque origin. Odoo's cookie helper normally reads
    // document.cookie; use a preview-local, empty cookie jar in its place.
    const { cookie } = load("@web/core/browser/cookie");
    const cookies = new Map();
    cookie.get = key => cookies.get(key);
    cookie.set = (key, value) => value === undefined ? cookies.delete(key) : cookies.set(key, value);
    const { browser } = load("@web/core/browser/browser");
    for (const name of ["localStorage", "sessionStorage"]) {
        try {
            void globalThis[name];
        } catch {
            Object.defineProperty(globalThis, name, {value: browser[name], configurable: true});
        }
    }

    for (const name of [
        "@web/env", "@web/core/templates", "@web/core/l10n/translation", "@web/core/ui/ui_service",
        "@web/core/hotkeys/hotkey_service", "@web/core/popover/popover_service",
        "@web/model/relational_model/relational_model", "@web/model/relational_model/utils",
        "@web/views/form/form_view", "@web/views/list/list_view", "@web/views/kanban/kanban_view",
    ]) load(name);
})();
