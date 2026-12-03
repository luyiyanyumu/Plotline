"""Local UI metadata supports preview and explicit, revision-checked edits."""
import ast
import base64
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from xml.etree import ElementTree as ET

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from code_agent.api.deps import CurrentUser, get_current_user
from code_agent.api.frontend_design_api import mount_frontend_design_api
from code_agent.codeintel.source_layouts import discover_layouts

BASE = "/api/v1/code/projects/p/frontend-design"
FORM = """<odoo><data>
  <record model="ir.ui.view" id="order_form">
    <field name="name">order.form</field><field name="model">test.order</field>
    <field name="arch" type="xml"><form string="订单"><header><button string="确认" name="confirm"/></header>
      <sheet><group string="抬头"><field name="partner_id"/><field name="name" string="编号"/>
        <field name="password" password="True"/><field name="private" invisible="1"/></group>
        <notebook><page string="明细"><field name="line_ids" string="行"><list><field name="name" string="货品"/>
          <field name="qty" optional="hide"/></list></field></page></notebook>
        <script>EXCLUDED</script><img src="http://example.invalid"/><div>EXCLUDED</div>
      </sheet></form></field>
  </record>
  <record model="ir.ui.view" id="order_tree"><field name="model">test.order</field>
    <field name="arch" type="xml"><tree string="全部订单"><field name="name"/><field name="state"/></tree></field>
  </record>
  <record model="ir.ui.view" id="patch"><field name="inherit_id" ref="base.form"/>
    <field name="arch" type="xml"><form string="EXCLUDED"/></field></record>
  <record model="ir.ui.view" id="search"><field name="arch"><search string="EXCLUDED"/></field></record>
  <record model="real.data" id="data"><field name="name">EXCLUDED</field></record>
  <record model="ir.actions.act_window" id="act"><field name="res_model">test.order</field></record>
  <menuitem id="orders" action="act"/>
</data></odoo>"""


def addon(root, name, *, application=False, xml=FORM):
    path = root / name
    (path / "views").mkdir(parents=True)
    (path / "__manifest__.py").write_text(repr({"application": application, "data": ["views/orders.xml"]}), encoding="utf-8")
    (path / "views/orders.xml").write_text(xml, encoding="utf-8")
    return path


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    sales = addon(root, "custom_addons/sales", application=True)
    (sales / "models").mkdir()
    (sales / "models/order.py").write_text(
        'raise AssertionError("Do not import model files")\n'
        'class Order:\n    _name = "test.order"\n    partner_id = fields.Many2one("res.partner", string="客户")\n'
        '    name = fields.Char("订单名")\n    state = fields.Selection([], "状态")\n'
        'class Other:\n    _name = "other.model"\n    partner_id = fields.Char(string="WRONG MODEL")\n', encoding="utf-8")
    addon(root, "custom_addons/inventory")
    (sales / "views/undeclared.xml").write_text(FORM, encoding="utf-8")
    (sales / "data").mkdir()
    (sales / "data/data.xml").write_text(FORM, encoding="utf-8")
    addon(root, "tests/mock")
    app = FastAPI()
    app.dependency_overrides[get_current_user] = lambda: CurrentUser("owner", "Owner", "user")
    def owned(uid, pid):
        if (uid, pid) != ("owner", "p"):
            raise KeyError(pid)
        return {"id": pid, "user_id": uid, "root_path": str(root)}
    mount_frontend_design_api(app, service=SimpleNamespace(get_owned=owned))
    with TestClient(app) as client:
        yield root, sales, client


def test_catalog_and_source_layout(project):
    _, sales, client = project
    result = client.get(BASE + "/source-layouts").json()
    assert len(result["views"]) == 4
    first = result["views"][0]
    assert first["kind"] == "form" and first["title"] == "订单" and first["module"] == "sales"
    assert len({v["id"] for v in result["views"]}) == 4
    assert result["default_id"] == first["id"]
    active = client.get(BASE + "/source-layouts", params={"active_path": "custom_addons/inventory/data/work.xml"}).json()
    assert active["views"][0]["module"] == "inventory"
    def nodes(v):
        r = client.get(BASE + "/source-layout", params={"path": v["path"], "view_id": v["id"]})
        assert r.status_code == 200
        def structure(items):
            return [{k: structure(value) if k == "children" else value for k, value in node.items()
                     if k not in {"nodeId", "moveGroup"}} for node in items]
        return structure(r.json()["nodes"])
    assert nodes(first) == [
        {"type": "action", "label": "确认"},
        {"type": "group", "label": "抬头", "children": [{"type": "field", "label": "客户"}, {"type": "field", "label": "编号"}]},
        {"type": "tabs", "label": "", "children": [{"type": "tab", "label": "明细", "children": [
            {"type": "list", "label": "行", "children": [{"type": "field", "label": "货品"}]}]}]}]
    listing = next(v for v in result["views"] if v["kind"] == "list" and v["module"] == "sales")
    assert nodes(listing) == [{"type": "list", "label": "全部订单", "children": [
        {"type": "field", "label": "订单名"}, {"type": "field", "label": "状态"}]}]
    (sales / "views/orders.xml").write_text("<odoo/>", encoding="utf-8")
    assert client.get(BASE + "/source-layout", params={"path": first["path"], "view_id": first["id"]}).status_code == 404


@pytest.mark.parametrize("path", [
    "../outside/views/orders.xml", "custom_addons/sales/data/data.xml", "custom_addons/sales/views/undeclared.xml",
    "/etc/passwd", "tests/mock/views/orders.xml", "custom_addons/sales/models/order.py", ".env",
])
def test_detail_bound_to_declared_visible_project_view(project, path):
    _, _, client = project
    assert client.get(BASE + "/source-layout", params={"path": path, "view_id": path + "#order_form"}).status_code == 404
    other = BASE.replace("/p/", "/another/")
    assert client.get(other + "/source-layouts").status_code == 404
    assert client.get(other + "/source-layout", params={"path": path, "view_id": path + "#order_form"}).status_code == 404


def test_empty_projects_unsupported_oversized_and_invalid_xml(tmp_path):
    root = tmp_path
    addon(root, "wrong", xml="<html><form/></html>")
    addon(root, "entities", xml='<!DOCTYPE odoo [<!ENTITY x "unexpected">]>' + FORM)
    addon(root, "invalid", xml="<odoo><unclosed>")
    addon(root, "oversized", xml=" " * (512 * 1024) + FORM)
    disabled = addon(root, "disabled")
    (disabled / "__manifest__.py").write_text(repr({"installable": False, "data": ["views/orders.xml"]}))
    assert discover_layouts({"root_path": str(root)}) == {"views": [], "default_id": ""}


def test_no_read_through_link(tmp_path):
    root = tmp_path / "project"
    app = addon(root, "sales")
    outside = addon(tmp_path, "outside")
    original = app / "views/orders.xml"
    original.unlink()
    try:
        original.symlink_to(outside / "views/orders.xml")
        (root / "linked").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("link unavailable on this filesystem")
    assert not discover_layouts({"root_path": str(root)})["views"]


def _view_request(client, filename="custom_addons/sales/views/orders.xml", xml_id="order_form"):
    params = {"path": filename, "view_id": filename + "#" + xml_id}
    response = client.get(BASE + "/source-layout", params=params)
    response.raise_for_status()
    doc = response.json()
    return {**params, "revision": doc["revision"]}, doc["nodes"]


def _all_nodes(nodes):
    for node in nodes:
        yield node
        yield from _all_nodes(node.get("children", []))


def _visual_css(rules):
    header = json.dumps({"version": 1, "rules": rules}, ensure_ascii=False, separators=(",", ":")).encode()
    body = "\n\n".join(rule["selector"] + " {\n" + "\n".join(
        f"  {name}: {value} !important;" for name, value in rule["declarations"].items()) + "\n}" for rule in rules)
    return f"/* code-agent-frontend-design:v1 {base64.b64encode(header).decode()} */\n{body}\n"


def test_native_visual_style_is_scoped_registered_editable_and_revision_checked(project):
    root, sales, client = project
    manifest = sales / "__manifest__.py"
    original_manifest = """# 订单模块
{
    "data": ["views/orders.xml"],
    "assets": {
        "web.assets_backend": [
            "sales/static/src/styles.scss"  # Existing style must remain first.
        ]
    }
}
""".replace("\n", "\r\n").encode("utf-8-sig")
    manifest.write_bytes(original_manifest)
    xml = sales / "views/orders.xml"
    original_xml = FORM.replace('<form string="订单">', "<form string=\"订单\" class='origin' >").encode("utf-8-sig")
    xml.write_bytes(original_xml)
    request, _ = _view_request(client)
    query = {"path": request["path"], "view_id": request["view_id"]}
    result = client.get(BASE + "/source-layout", params=query).json()
    info = result["visualStyle"]
    assert info["css"] == info["sha1"] == "" and not info["protected"]
    assert info["manifestPath"] == manifest.relative_to(root).as_posix()
    asset = root / info["path"]
    assert not asset.exists() and not (sales / "static").exists()
    rules = [{"selector": '.o_form_renderer label[for^="partner_id_"]', "declarations": {"color": "red"}},
             {"selector": '.o_form_renderer .o_list_table th[data-name="name"]', "declarations": {"font-size": "15px"}},
             {"selector": ".o_form_renderer .nav-link:nth-of-type(2)", "declarations": {"translate": "-4px 8px"}}]
    css = _visual_css(rules)
    payload = {**request, "css": css, "expected_sha1": ""}
    endpoint = BASE + "/source-styles"
    saved = client.put(endpoint, json=payload)
    assert saved.status_code == 200, saved.text
    data = saved.json()
    assert set(data["changed_paths"]) == {info["path"], info["manifestPath"], request["path"]}
    scope = info["scope"]
    assert xml.read_bytes() == original_xml.replace(b"class='origin'", f"class='origin {scope}'".encode())
    assert data["revision"] != request["revision"]
    assert asset.read_bytes() == (f"@scope (.{scope}) {{\n" + css + "}\n").encode()
    registered = ast.literal_eval(manifest.read_text("utf-8-sig"))["assets"]["web.assets_backend"]
    assert registered == ["sales/static/src/styles.scss", asset.relative_to(sales.parent).as_posix()]
    assert manifest.read_bytes().startswith(b"\xef\xbb\xbf") and original_manifest.count(b"\r\n") + 1 == manifest.read_bytes().count(b"\r\n")
    assert b'  # Existing style must remain first.\r\n' in manifest.read_bytes()
    loaded = client.get(BASE + "/source-layout", params=query).json()
    assert loaded["visualStyle"] == data["visualStyle"] and loaded["visualStyle"]["css"] == css
    assert info["path"] not in [asset["path"] for asset in loaded["native"]["projectStyles"]]
    assert client.put(endpoint, json=payload).status_code == 409
    payload["revision"] = data["revision"]
    assert client.put(endpoint, json=payload).status_code == 409
    payload["expected_sha1"] = data["visualStyle"]["sha1"]
    assert client.put(endpoint, json=payload).json()["changed_paths"] == []
    _, other = _view_request(client, xml_id="order_tree")
    assert other
    edited = client.put(BASE + "/source-layout", json={
        **query, "revision": data["revision"], "edits": [{"node_id": data["nodes"][0]["nodeId"], "label": "提交"}]})
    assert edited.status_code == 200 and edited.json()["visualStyle"]["css"] == css
    payload["revision"] = edited.json()["revision"]
    payload["css"] = _visual_css([])
    reset = client.put(endpoint, json=payload)
    assert reset.status_code == 200 and reset.json()["changed_paths"] == [info["path"]]
    assert " !important;" not in asset.read_text("utf-8")
    asset.write_text("/* maintained by developer */\n", "utf-8")
    external = client.get(BASE + "/source-layout", params=query).json()["visualStyle"]
    assert external["protected"] and external["reason"]
    payload["expected_sha1"] = external["sha1"]
    assert client.put(endpoint, json=payload).status_code == 409
    assert asset.read_text("utf-8") == "/* maintained by developer */\n"


@pytest.mark.parametrize("selector,properties", [
    ("div,body", {"color": "red"}), ("div", {"background-image": "none"}), ("div", {"color": "url(no)"}),
    ("div", {"translate": "1000001px"}), ("div", {"color": "red; display: none"}),
    ('label[onclick="yes"]', {"color": "red"}),
])
def test_native_visual_rejects_unmanaged_rules_without_partial_write(project, selector, properties):
    root, sales, client = project
    request, _ = _view_request(client)
    manifest = sales / "__manifest__.py"
    xml = root / request["path"]
    original = (manifest.read_bytes(), xml.read_bytes())
    css = _visual_css([{"selector": selector, "declarations": properties}])
    payload = {**request, "expected_sha1": "", "css": css}
    assert client.put(BASE + "/source-styles", json=payload).status_code == 422
    assert (manifest.read_bytes(), xml.read_bytes()) == original and not (sales / "static").exists()


def test_native_visual_write_resolves_view_and_rolls_back_failed_registration(project, monkeypatch):
    from code_agent.codeintel import source_layout_styles as visual
    root, sales, client = project
    request, _ = _view_request(client)
    manifest = sales / "__manifest__.py"
    xml = root / request["path"]
    before = manifest.read_bytes(), xml.read_bytes()
    payload = {**request, "expected_sha1": "", "css": _visual_css([{"selector": ".row", "declarations": {"gap": "2px"}}])}
    endpoint = BASE + "/source-styles"
    assert client.put(endpoint.replace("/p/", "/another/"), json=payload).status_code == 404
    assert client.put(endpoint, json={**payload, "path": "../orders.xml"}).status_code == 404
    replace = visual.os.replace
    def reject_manifest(source, target):
        if target == manifest:
            raise PermissionError("file in use")
        replace(source, target)
    monkeypatch.setattr(visual.os, "replace", reject_manifest)
    assert client.put(endpoint, json=payload).status_code >= 400
    assert (manifest.read_bytes(), xml.read_bytes()) == before
    assert not (sales / "static").exists() and not list(sales.rglob(".plotline-*"))


def test_parallel_visual_saves_register_distinct_views_without_overwriting_manifest(project):
    _, sales, client = project
    other_view = "views/other.xml"
    (sales / other_view).write_text(FORM.replace("order_form", "other_form"), encoding="utf-8")
    manifest = sales / "__manifest__.py"
    manifest.write_text(repr({"data": ["views/orders.xml", other_view], "assets": {}}), encoding="utf-8")
    requests = [_view_request(client)[0],
                _view_request(client, "custom_addons/sales/" + other_view, "other_form")[0]]
    css = _visual_css([{"selector": ".o_form_renderer", "declarations": {"opacity": "0.8"}}])
    def save(request):
        return client.put(BASE + "/source-styles", json={**request, "expected_sha1": "", "css": css})
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(save, requests))
    assert [reply.status_code for reply in replies] == [200, 200]
    assets = {reply.json()["visualStyle"]["path"].removeprefix("custom_addons/") for reply in replies}
    assert len(assets) == 2
    assert set(ast.literal_eval(manifest.read_text("utf-8"))["assets"]["web.assets_backend"]) == assets


def test_managed_style_survives_crlf_checkout_and_reset(project):
    root, _, client = project
    request, _ = _view_request(client)
    css = _visual_css([{"selector": ".o_form_renderer", "declarations": {"gap": "4px"}}])
    saved = client.put(BASE + "/source-styles", json={**request, "expected_sha1": "", "css": css}).json()
    asset = root / saved["visualStyle"]["path"]
    asset.write_bytes(asset.read_bytes().replace(b"\n", b"\r\n"))
    loaded = client.get(BASE + "/source-layout", params={k: request[k] for k in ("path", "view_id")}).json()
    assert loaded["visualStyle"]["css"] == css and not loaded["visualStyle"]["protected"]
    reset = client.put(BASE + "/source-styles", json={
        **request, "revision": loaded["revision"], "expected_sha1": loaded["visualStyle"]["sha1"], "css": _visual_css([])})
    assert reset.status_code == 200 and b"\r\n" in asset.read_bytes()


def test_layout_editor_preserves_nonlayout_bytes_and_reopens_saved_design(project):
    _, sales, client = project
    xml = sales / "views/orders.xml"
    old = '<?xml version="1.0" encoding="utf-8"?>\n<!-- 项目说明 -->\n' + FORM
    a = """<field name="partner_id" context="{'hint': ' string=&quot;unchanged&quot; >'}" />"""
    b = """<field name="name" string = '编号' readonly="state != 'draft'"/>"""
    old = old.replace('<field name="partner_id"/><field name="name" string="编号"/>', a + '\n     ' + b)
    original = old.replace('\n', '\r\n').encode("utf-8-sig")
    xml.write_bytes(original)
    data, nodes = _view_request(client)
    fields = {node["label"]: node for node in _all_nodes(nodes)}
    one, two = fields["客户"], fields["编号"]
    assert one["moveGroup"] == two["moveGroup"]
    edits = [{"node_id": one["nodeId"], "move": "down"},
             {"node_id": one["nodeId"], "label": '客户 "A&B"'},
             {"node_id": two["nodeId"], "label": "订单 '编号'"}]
    response = client.put(BASE + "/source-layout", json={**data, "edits": edits})
    assert response.status_code == 200, response.text
    expected_a = a.replace(" />", ' string="客户 &quot;A&amp;B&quot;" />')
    expected_b = b.replace("'编号'", "'订单 &apos;编号&apos;'")
    expected = original.replace((a + '\r\n     ' + b).encode(), (expected_b + '\r\n     ' + expected_a).encode())
    assert xml.read_bytes() == expected
    saved, current = _view_request(client)
    reopened = client.get(BASE + "/source-layout", params={"path": data["path"], "view_id": data["view_id"]}).json()
    assert response.json() == reopened
    native = reopened["native"]
    source_map = native["sourceMap"]
    tree = ET.fromstring(native["arch"])
    for field in current[1]["children"]:
        el = tree
        for index in source_map[field["nodeId"]]["path"]:
            el = el[index]
        assert el.get("string") == field["label"]
    assert saved["revision"] != data["revision"]
    assert [f["label"] for f in current[1]["children"]] == ["订单 '编号'", '客户 "A&B"']
    assert client.put(BASE + "/source-layout", json={**data, "edits": edits}).status_code == 409
    assert xml.read_bytes() == expected


def test_native_view_uses_original_arch_and_synthetic_relations(project):
    _, sales, client = project
    manifest = sales / "__manifest__.py"
    manifest.write_text(repr({"depends": ["purchase"], "data": ["views/orders.xml"]}), encoding="utf-8")
    xml = sales / "views/orders.xml"
    xml.write_text(FORM.replace('<button string="确认"', '<field name="state" widget="statusbar" '
                    'statusbar_visible="draft,done"/><button string="确认"')
                    .replace('<sheet>', '<sheet><field name="create_date" widget="date"/><field name="write_uid"/>')
                    .replace('</sheet></form>', '</sheet><chatter/></form>')
                    .replace('<field name="qty" optional="hide"/>','<field name="product_id"/><field name="price_unit"/>'),
                    encoding="utf-8")
    (sales / "models" / "order.py").write_text(
        'raise Exception("Project code must never run")\nclass Order:\n'
        '    _name = "test.order"\n    _description = "模拟源模型"\n    _inherit = ["mail.thread", "mail.activity.mixin"]\n'
        '    state = fields.Selection([("draft", "草稿"), ("done", "完成")], default=run_business_code())\n'
        '    line_ids = fields.One2many("purchase.order.line", "parent_id")\n'
        '    partner_id = fields.Many2one("res.partner", string="客户")\n', encoding="utf-8")
    params, nodes = _view_request(client)
    native = client.get(BASE + "/source-layout", params=params).json()["native"]
    tree = ET.fromstring(native["arch"])
    assert native["model"] == "test.order" and native["kind"] == "form"
    assert native["hasActivities"]
    assert tree.find("sheet/notebook/page/field/list") is not None and tree.find("chatter") is not None
    assert tree.find("header/field").get("widget") == "statusbar"
    assert tree.find(".//script") is None and tree.find(".//img") is None
    fields = native["fields"]
    assert fields["test.order"]["state"]["selection"] == [["draft", "草稿"], ["done", "完成"]]
    assert fields["purchase.order.line"]["product_id"] == {"type": "many2one", "relation": "product.product", "string": "产品"}
    assert fields["purchase.order.line"]["price_unit"]["type"] == "float"
    assert fields["test.order"]["create_date"]["type"] == "datetime"
    assert fields["test.order"]["write_uid"]["relation"] == "res.users"
    data = native["records"]
    record = data["test.order"][0]
    assert record["state"] == "draft"
    assert record["create_date"] == "2026-01-01 09:30:00"
    linked = next(row for row in data["purchase.order.line"] if row["id"] == record["line_ids"][0])
    assert linked["parent_id"] == record["id"] and linked["price_unit"] > 0
    assert any(row["id"] == linked["product_id"] for row in data["product.product"])
    by_id = {node["nodeId"]: node for node in _all_nodes(nodes) if "nodeId" in node}
    assert set(native["sourceMap"]) == set(by_id)
    for node_id, ref in native["sourceMap"].items():
        node = tree
        for index in ref["path"]:
            node = node[index]
        assert node.tag == ref["tag"] and node.get("name", "") == ref["name"]
        assert by_id[node_id]["type"] in {"group", "list", "tab", "field", "action"}


def test_native_inheritance_preserves_identity_and_reports_unresolved_patches(project):
    _, sales, client = project
    extension = """
      <record id="extended" model="ir.ui.view"><field name="inherit_id" ref="order_form"/>
        <field name="arch" type="xml">
          <xpath expr="//group/field[@name='partner_id']" position="before"><field name="inherited"/></xpath>
          <field name="name" position="attributes"><attribute name="string">继承标题</attribute></field>
        </field></record>
      <record id="unresolved" model="ir.ui.view"><field name="inherit_id" ref="extended"/>
        <field name="arch" type="xml">
          <field name="partner_id" position="replace"><field name="orphan"/></field>
          <xpath expr="//missing" position="inside"><field name="orphan"/></xpath>
        </field></record>
    """
    (sales / "views/orders.xml").write_text(FORM.replace("</data>", extension + "</data>"), encoding="utf-8")
    params, _ = _view_request(client)
    native = client.get(BASE + "/source-layout", params=params).json()["native"]
    tree = ET.fromstring(native["arch"])
    children = tree.find("sheet/group").findall("field")
    assert [f.get("name") for f in children[:3]] == ["inherited", "partner_id", "name"]
    assert children[2].get("string") == "继承标题" and tree.find(".//field[@name='orphan']") is None
    paths = {tuple(ref["path"]) for ref in native["sourceMap"].values()}
    assert (1, 0, 1) in paths and (1, 0, 0) not in paths and (1, 0, 2) not in paths
    assert any("sales.unresolved" in warning for warning in native["warnings"])


def test_native_linked_views_use_project_priority_and_explicit_xml_ids(project):
    _, sales, client = project
    model_file = sales / "models/order.py"
    with model_file.open("a", encoding="utf-8") as out:
        out.write('\nclass Extension:\n    _inherit = "test.order"\n    can_submit = fields.Boolean()\n'
                  '    line_ids = fields.One2many("test.line", "order_id")\n'
                  '    default_lines = fields.One2many("test.line", "order_id")\n'
                  '    other_lines = fields.One2many("test.line", "order_id")\n'
                  '    missing_lines = fields.One2many("test.line", "order_id")\n'
                  'class Line:\n    _name = "test.line"\n    cost = fields.Float("单价")\n'
                  '    memo = fields.Char("摘要")\n    state = fields.Char("状态")\n    active = fields.Boolean()\n')
    views = """
    <record model="ir.ui.view" id="secondary"><field name="model">test.line</field>
      <field name="arch"><list><field name="memo"/></list></field></record>
    <record model="ir.ui.view" id="first"><field name="model">test.line</field><field name="priority" eval="5"/>
      <field name="arch"><list decoration-muted="not active"><field name="cost"/></list></field></record>
    <record model="ir.ui.view" id="extended"><field name="inherit_id" ref="secondary"/>
      <field name="arch"><field name="memo" position="after"><field name="state"/></field></field></record>
    """
    added = """<field name="default_lines"/><field name="other_lines" context="{'list_view_ref':'sales.secondary', 'default_id': parent.id}"/>
      <field name="missing_lines" context="{'list_view_ref': 'sales.absent'}"/>"""
    (sales / "views/orders.xml").write_text(FORM.replace("</data>", views + "</data>")
                                            .replace('name="qty" optional="hide"', 'name="qty" readonly="not parent.can_submit"')
                                            .replace("</sheet>", added + "</sheet>"), encoding="utf-8")
    params, _ = _view_request(client)
    native = client.get(BASE + "/source-layout", params=params).json()["native"]
    subviews = native["subviews"]["test.line"]
    assert set(subviews) == {"list", "sales.secondary"}
    listing = ET.fromstring(subviews["list"]["arch"])
    assert [f.get("name") for f in listing] == ["cost", "active"]
    assert listing[-1].get("column_invisible") == "True"
    assert ET.fromstring(native["arch"]).find("./field[@name='can_submit']").get("invisible") == "True"
    assert [f.get("name") for f in ET.fromstring(subviews["sales.secondary"]["arch"])] == ["memo", "state"]
    assert any("sales.absent" in warning for warning in native["warnings"])
    assert not any(ref["name"] in {"cost", "memo"} for ref in native["sourceMap"].values())
    assert native["fields"]["test.line"]["cost"]["type"] == "float"
    assert native["records"]["test.line"][0]["cost"] > 0


@pytest.mark.parametrize("version,expected", [("17.0.3.2", 17), ("18.0", 18), ("1.0", None), ("19.0.2", 19)])
def test_native_runtime_requires_compatible_project_version(project, version, expected):
    _, sales, client = project
    (sales / "__manifest__.py").write_text(repr({"version": version, "data": ["views/orders.xml"]}), encoding="utf-8")
    params, _ = _view_request(client, xml_id="order_tree")
    native = client.get(BASE + "/source-layout", params=params).json()["native"]
    assert native["projectMajor"] == expected and native["runtimeVersion"] == "19.0.20260908"
    if expected in {17, 18}:
        assert "Odoo " + str(expected) in native["unavailableReason"] and native["arch"] == ""
    else:
        assert "unavailableReason" not in native and ET.fromstring(native["arch"]).tag == "list"
        assert any("tree" in msg for msg in native["warnings"])
        assert any("未指明" in msg for msg in native["warnings"]) == (expected is None)


def test_move_nested_elements_while_renaming_child_fields(project):
    _, sales, client = project
    xml = sales / "views/orders.xml"
    a = '<group string="一"><field name="first"/><field name="second"/></group>'
    b = '<group string="二"><field name="third"/></group>'
    xml.write_text(FORM.replace('<header>', a + '\n    ' + b + '<header>'), encoding="utf-8")
    original = xml.read_bytes()
    data, nodes = _view_request(client)
    by_label = {n["label"]: n["nodeId"] for n in _all_nodes(nodes) if "nodeId" in n}
    edits = [{"node_id": by_label["一"], "move": "down"},
             {"node_id": by_label["first"], "move": "down"},
             {"node_id": by_label["first"], "label": "第一项"}]
    assert client.put(BASE + "/source-layout", json={**data, "edits": edits}).status_code == 200
    before = original.index(a.encode())
    between = original[before + len(a.encode()):original.index(b.encode())]
    after = a.replace('<field name="first"/><field name="second"/>',
                      '<field name="second"/><field name="first" string="第一项"/>')
    assert xml.read_bytes() == original.replace(a.encode() + between + b.encode(), b.encode() + between + after.encode())


def test_invalid_or_stale_batch_leaves_file_untouched(project):
    _, sales, client = project
    path = sales / "views/orders.xml"
    data, nodes = _view_request(client)
    original = path.read_bytes()
    rename = {"node_id": nodes[1]["nodeId"], "label": "新组"}
    for bad in [
        {"node_id": "n999999", "label": "不能写入"},
        {"node_id": nodes[0]["nodeId"], "move": "down"},
        {"node_id": nodes[1]["nodeId"], "label": "invalid\u0001"},
        {**rename, "move": "down"},
        {**rename, "name": "new_model_field"},
    ]:
        assert client.put(BASE + "/source-layout", json={**data, "edits": [rename, bad]}).status_code == 422
        assert path.read_bytes() == original
    assert client.put(BASE.replace("/p/", "/other/") + "/source-layout",
                      json={**data, "edits": [rename]}).status_code == 404
    bad_path = "custom_addons/sales/views/undeclared.xml"
    assert client.put(BASE + "/source-layout", json={**data, "path": bad_path, "view_id": bad_path + "#order_form",
                                                      "edits": [rename]}).status_code == 404
    path.write_bytes(original + b"\n<!-- manual edit -->")
    assert client.put(BASE + "/source-layout", json={**data, "edits": [rename]}).status_code == 409
    assert path.read_bytes() == original + b"\n<!-- manual edit -->"


def test_concurrent_layout_saves_commit_only_one_revision(project):
    _, sales, client = project
    data, nodes = _view_request(client)
    def save(label):
        return client.put(BASE + "/source-layout", json={**data, "edits": [{"node_id": nodes[1]["nodeId"], "label": label}]})
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(save, ["甲", "乙"]))
    assert sorted(response.status_code for response in responses) == [200, 409]
    winner = next(r for r in responses if r.is_success).json()
    assert _view_request(client)[0]["revision"] == winner["revision"]
    assert (sales / "views/orders.xml").read_text(encoding="utf-8").count('string="' + winner["nodes"][1]["label"] + '"') == 1


def test_layout_write_failure_preserves_original_and_removes_temporary(project, monkeypatch):
    from code_agent.codeintel import source_layouts

    _, sales, client = project
    path = sales / "views/orders.xml"
    data, nodes = _view_request(client)
    old = path.read_bytes()
    def refuse_replace(src, dst):
        raise PermissionError("fixture write interrupted")
    monkeypatch.setattr(source_layouts.os, "replace", refuse_replace)
    response = client.put(BASE + "/source-layout", json={**data, "edits": [{"node_id": nodes[0]["nodeId"], "label": "更新"}]})
    assert response.status_code == 500
    assert path.read_bytes() == old
    assert not list(path.parent.glob(".layout-*.tmp"))
