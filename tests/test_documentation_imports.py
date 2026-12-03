import pytest

from code_agent.codeintel.documentation_imports import documentation_import_positions


def positions(language, source):
    return [(item["line"], item["character"]) for item in documentation_import_positions(language, source)]


def test_python_uses_actual_import_aliases_and_utf16_offsets():
    source = (
        '"""\r\nfrom ignored import String\r\n"""\r\n'
        'name = "😀"; import requests as client\r\n'
        'try:\r\n'
        '    from vendor import (\r\n'
        '        Äpfel as Apple, # from ignored import Comment\r\n'
        '        Pear,\r\n'
        '    )\r\n'
        'except ImportError:\r\n'
        '    from local import *\r\n'
    )
    assert positions("python", source) == [(3, 20), (6, 8), (7, 8)]
    assert positions("python", "import broken(") == []


def test_javascript_prewarms_bindings_and_side_effect_module_paths():
    source = (
        '#!/usr/bin/env node\n'
        '"use strict";\n'
        '/* import Fake from "fake"; */\n'
        'import Default, {\n'
        '  /*😀*/ Member as Alias,\n'
        '  Other,\n'
        '} from "vendor"; import "side-effects" with { type: "json" };\n'
        'import * as utils from "utils"\n'
        'const fake = `\nimport Wrong from "wrong";\n`;\n'
    )
    assert positions("javascript", source) == [(3, 7), (4, 9), (4, 19), (5, 2), (6, 25), (7, 12)]


def test_typescript_handles_type_modifiers_without_confusing_an_import_named_type():
    source = (
        'import type Widget from "vendor";\n'
        'import type { Shape as Alias } from "vendor";\n'
        'import { type Geometry, type as name } from "vendor";\n'
        'import type from "value";\n'
    )
    assert positions("typescriptreact", source) == [(0, 12), (1, 14), (1, 23), (2, 14), (2, 24), (2, 32), (3, 7)]


def test_assert_call_after_javascript_import_is_an_independent_statement():
    assert positions("javascript", 'import Value from "vendor"\nassert(Value);') == [(0, 7)]


@pytest.mark.parametrize("source", [
    'import("dynamic");',
    'import.meta.url;',
    'import Broken, Extra from "invalid";',
    'import { Broken, Extra } from "invalid" "trailing";',
    'import Broken from "invalid" with { type: bad };',
    'const fake = /import Fake from "invalid"/;',
    '`\nimport Fake from "invalid";\n`;',
])
def test_javascript_rejects_non_import_clauses(source):
    assert positions("javascript", source) == []


def test_go_handles_plain_grouped_aliased_and_raw_paths():
    source = (
        'package example\r\n'
        'import "fmt"\r\n'
        'import (\r\n'
        '  alias "example.org/library"\r\n'
        '  _ "embed" // import "ignored"\r\n'
        '  . `example.org/raw`\r\n'
        ')\r\n'
        'func run() {\r\n  ignored := `import "ignored"`\r\n}\r\n'
    )
    assert positions("go", source) == [(1, 8), (3, 9), (4, 5), (5, 5)]
    assert positions("go", 'package x; import ("bad" "extra")') == []


def test_java_reuses_the_explicit_type_scanner_and_unknown_languages_use_the_fallback():
    assert positions("java", "import vendor.Widget;") == [(0, 14)]
    assert positions("unknown", "import vendor.Widget;") == []
