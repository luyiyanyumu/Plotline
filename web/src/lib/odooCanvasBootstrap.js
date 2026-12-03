// Runs in the opaque-origin preview frame before any Odoo modules.
(() => {
    const storage = () => {
        const entries = new Map();
        return {
            get length() { return entries.size; },
            getItem: key => entries.get(String(key)) ?? null,
            setItem: (key, value) => entries.set(String(key), String(value)),
            removeItem: key => entries.delete(String(key)),
            key: index => [...entries.keys()][index] ?? null,
            clear: () => entries.clear(),
        };
    };
    for (const name of ["localStorage", "sessionStorage"]) {
        Object.defineProperty(window, name, { value: storage() });
    }
    Object.defineProperty(document, "cookie", { get: () => "", set: () => {} });
    window.odoo = {
        debug: "",
        __session_info__: {
            uid: 1, name: "本地预览", partner_id: 1, is_internal_user: true,
            user_context: { uid: 1, lang: "zh_CN", tz: "Asia/Shanghai", allowed_company_ids: [1] },
            user_companies: { current_company: 1, allowed_companies: { 1: { id: 1, name: "示例公司", currency_id: 1 } } },
            currencies: { 1: { symbol: "¥", position: "before", digits: [69, 2] } },
            cache_hashes: {}, server_version_info: [19, 0, 0, "final", 0, ""],
            bundle_params: { lang: "zh_CN" },
        },
    };
})();
