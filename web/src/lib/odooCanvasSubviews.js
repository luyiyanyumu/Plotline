// Runs inside the preview frame. Odoo's FormController normally calls loadSubViews
// before building the relational model. The canvas mounts the renderer directly.
(() => {
    function defaultArch(kind, fields) {
        // ir.ui.view._get_default_{list,kanban}_view expose one record-name field.
        // display_name also carries the mock label for models using a custom _rec_name.
        const name = fields.name ? "name" : "display_name";
        if (kind === "list") return '<list><field name="' + name + '"/></list>';
        if (kind === "kanban") return '<kanban><templates><t t-name="card"><field name="' + name + '"/></t></templates></kanban>';
        throw new Error("此关联视图缺少项目里的 " + kind + " 定义。");
    }

    globalThis.plotlinePrepareSubviews = async (native, archInfo, models, use, warnings = [], isSmall = false) => {
        const viewService = {
            async loadViews({ resModel, views, context = {} }) {
                const fields = models[resModel]?.fields;
                if (!fields) throw new Error("缺少关联模型 " + resModel + " 的本地字段定义。");
                const entries = native.subviews?.[resModel] || {};
                const result = {};
                for (const [, kind] of views) {
                    const ref = context[kind + "_view_ref"];
                    const view = entries[ref || kind];
                    if (!view) {
                        const message = "未找到 " + (ref || resModel) + " 的本地关联视图，使用 Odoo 默认" + (kind === "list" ? "列表" : "视图") + "。";
                        if (!warnings.includes(message)) warnings.push(message);
                    }
                    result[kind] = view || { arch: defaultArch(kind, fields), id: false };
                }
                return { fields, relatedModels: models, views: result };
            },
        };
        if (native.kind === "form") {
            const { loadSubViews } = use("@web/views/form/form_controller");
            await loadSubViews(archInfo.fieldNodes, native.fields[native.model], {}, native.model, viewService, isSmall);
        }
        return viewService;
    };
})();
