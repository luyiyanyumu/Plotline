import pytest

from code_agent.codeintel.java_documentation_imports import (
    JavaDocumentationImport,
    java_documentation_import_at,
    java_documentation_imports,
)


def test_only_explicit_single_type_imports_are_candidates():
    source = (
        "package my.project;\n"
        "import static vendor.Owner.Member;\n"
        "import static vendor.Owner.*;\n"
        "import vendor.other.*;\n"
        "import module java.sql;\n"
        "import module.Accepted;\n"
        "import vendor.Outer.Inner;\n"
        "public class Main { import misleading.Nested; }\n"
        "import misleading.AfterType;\n"
    )
    assert java_documentation_imports(source) == (
        JavaDocumentationImport("module.Accepted", 5, 14, 22),
        JavaDocumentationImport("vendor.Outer.Inner", 6, 20, 25),
    )


def test_comments_and_multiline_imports_use_utf16_positions():
    source = (
        "\ufeff// import ignored.First;\r\n"
        "import /* import ignored.Second; */ vendor\r"
        " . Outer\n"
        " . /*😀*/ 𐐀$金\u0301; import vendor.Next;\n"
    )
    first, second = java_documentation_imports(source)
    assert first == JavaDocumentationImport("vendor.Outer.𐐀$金\u0301", 3, 10, 15)
    assert second == JavaDocumentationImport("vendor.Next", 3, 31, 35)
    assert first.position == {"line": 3, "character": 10}
    assert java_documentation_import_at(source, 3, 11) == first
    assert java_documentation_import_at(source, 3, 15) is None
    assert java_documentation_import_at(source, 2, 4) is None


def test_package_annotations_hide_literals_and_support_comments():
    source = (
        '@docs.Tag(text = "import fake.String;", delimiter = \')\', nested = @docs.Example("("))\n'
        '@docs.Notes("""\nimport fake.Block; )\n""")\n'
        'package example.packageinfo;\n'
        'import /* another comment */ real.Δουλειά;\n'
    )
    assert [entry.name for entry in java_documentation_imports(source)] == ["real.Δουλειά"]


@pytest.mark.parametrize("source", [
    "import vendor..Wrong; import misleading.After;",
    "import vendor.class;",
    "import vendor.1Type;",
    "import vendor.Type\nclass Main {}",
    "import vendor.Type extra;",
    "import vendor.Type/* unfinished;",
    '"""\nimport fake.TextBlock;\n"""',
    '@Tag("import fake.String;") class Main { import fake.Nested; }',
    r"/* \u002a\u002f class Main {} /* */ import misleading.After;",
])
def test_invalid_or_non_header_imports_are_not_candidates(source):
    assert java_documentation_imports(source) == ()
