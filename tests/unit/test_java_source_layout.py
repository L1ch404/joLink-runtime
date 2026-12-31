from pathlib import Path

import pytest

from jolink_runtime.launch.java_source_layout import java_headers, javadoc_declarations, source_relative_path


@pytest.mark.parametrize(
    ("text", "expected"),
    [
    ("class Foo {}", "Foo.java"),
    ("public record Foo(int value) {}", "Foo.java"),
        ("package a.b; class Foo {}", "a/b/Foo.java"),
        (
            "/* package fake; */ // class Fake {}\npackage a /* gap */ . b;",
            "a/b/Foo.java",
        ),
        (
            '@Note(text="package wrong;", type=Object.class) package real; ',
            "real/Foo.java",
        ),
        ('class Foo { String x="package wrong;"; }', "Foo.java"),
        ("import a.B; class Foo {}", "Foo.java"),
        (r"\u0070ackage a.\u0062; class Foo {}", "a/b/Foo.java"),
        (r"// comment\u000apackage a;", "a/Foo.java"),
        (r"// comment\\u000apackage fake;", "Foo.java"),
        ("package $a.中文; class Foo {}", "$a/中文/Foo.java"),
        ("package a..b;", None),
        ("package a", None),
        ("package ../../a;", None),
        ("@Note(value={Object.class, String.class}) package a;", "a/Foo.java"),
    ],
)
def test_source_header(text, expected):
    result = source_relative_path(text.encode(), "Foo.java", "UTF-8")
    assert result == (Path(expected) if expected else None)


def test_source_encoding_and_package_info():
    text = "@Deprecated package 中文;"
    assert source_relative_path(text.encode("gbk"), "package-info.java", "GBK") == Path(
        "中文/package-info.java"
    )


def test_javadoc_tracks_same_named_fields_in_different_enclosing_types():
    def signature(owner):
        source = "class Outer {\n"
        for name in ("First", "Second"):
            tag = '/** @plexus.configuration default-value="中文" */' if owner == name else ""
            source += f'class {name} {{ {tag} @Tags({{"a", "b"}}) String value; }}\n'
        return javadoc_declarations((source + "}").encode("gbk"), "gbk")

    assert signature("First") != signature("Second")


def test_javadoc_ignores_method_edits_and_comment_like_literals():
    source = b'''class Example {
        /** @plexus.requirement */ Runnable task;
        String run() {
            String text = """
                " } /** not a tag */ {
                """;
            // /** not a tag */
            return "text; /* } */";
        }
    }'''
    before = javadoc_declarations(source, "UTF-8")
    assert len(before) == 1
    assert before == javadoc_declarations(source.replace(b"not a tag", b"edited"), "UTF-8")
    assert before == javadoc_declarations(source.replace(b"return", b"int x=1; return"), "UTF-8")
    assert before != javadoc_declarations(source.replace(b"task;", b"other;"), "UTF-8")


@pytest.mark.parametrize("signature", [
    "int f() throws Exception",
    "@A(value=1, type=String.class) int f()",
    "@A(names={\"x\",\"y\"}) int f() throws IOException, SQLException",
    "int f(@A(value=1) int arg)",
])
def test_compiler_headers_ignore_bodies_not_annotations_or_throws(signature):
    def header(declaration, value):
        text = f"class C {{ {declaration} {{ return {value}; }} }}"
        return java_headers(text.encode(), "UTF-8")
    assert header(signature, 1) == header(signature, 2)
    assert header(signature, 1) != header(signature.replace("f(", "g("), 1)
    assert header(signature, 1) != header("@B " + signature, 1)
    assert header("int f() throws IOException", 1) != header("int f() throws Exception", 1)


def test_compiler_headers_preserve_field_initializers_and_nested_declarations():
    source = b"class C { Object o = new Object() { int x = 2; }; record R(@A(k=1) int v) { static final int N=2; } }"
    assert java_headers(source, "utf-8") == source
