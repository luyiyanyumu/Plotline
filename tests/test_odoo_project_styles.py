from code_agent.codeintel.native_odoo_view import _project_modules
from code_agent.codeintel.odoo_project_styles import read_project_styles


def test_project_styles_follow_local_manifests_and_load_without_remote_assets(tmp_path):
    def addon(name, assets, depends=()):
        folder = tmp_path / "addons" / name
        static = folder / "static"
        static.mkdir(parents=True)
        paths = []
        for filename, css in assets:
            (static / filename).write_text(css, encoding="utf-8")
            paths.append(f"{name}/static/{filename}")
        manifest = {"depends": list(depends), "assets": {"web.assets_backend": paths}}
        (folder / "__manifest__.py").write_text(repr(manifest), encoding="utf-8")
        return folder

    addon("base_ui", [("base.css", ".o_form_view {color: #345}")])
    orders = addon("orders", [
        ("form.scss", ".o_form_view { & .o_field_widget { opacity: .8 } }"),
        ("external.css", ".banner {background:url(https://example.invalid/banner)}"),
    ], depends=["base_ui"])
    addon("unrelated", [("other.css", ".o_form_view {display:none}")])
    directories = (entry[0] for entry in _project_modules(tmp_path, orders))
    styles, warnings = read_project_styles(tmp_path, directories)
    assert [item["path"] for item in styles] == [
        "addons/base_ui/static/base.css", "addons/orders/static/form.scss",
    ]
    assert len(warnings) == 1 and "external.css" in warnings[0]
