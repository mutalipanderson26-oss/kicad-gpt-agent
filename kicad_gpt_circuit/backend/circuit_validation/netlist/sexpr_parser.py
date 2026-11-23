from __future__ import annotations

from dataclasses import dataclass
from typing import TypeAlias


SExpression: TypeAlias = str | list["SExpression"]


@dataclass(frozen=True, slots=True)
class Token:
    """
    S-expression词法单元。

    value:
        去除引号后的字符串内容，或者左/右括号。

    line、column:
        词法单元在原始文件中的起始位置，均从1开始。
    """

    value: str
    line: int
    column: int


class SExpressionParseError(ValueError):
    """S-expression词法或语法解析错误。"""

    def __init__(
        self,
        message: str,
        line: int | None = None,
        column: int | None = None,
    ) -> None:
        self.line = line
        self.column = column

        if line is not None and column is not None:
            full_message = f"{message}，位置：第{line}行，第{column}列"
        else:
            full_message = message

        super().__init__(full_message)


def tokenize_sexpr(text: str) -> list[Token]:
    """
    将S-expression文本转换为Token列表。

    支持：
    - 左右括号
    - 普通原子
    - 双引号字符串
    - 常见转义字符
    - 分号开头的行注释
    """
    tokens: list[Token] = []

    index = 0
    line = 1
    column = 1
    length = len(text)

    while index < length:
        char = text[index]

        # 普通空白
        if char in " \t\r":
            index += 1
            column += 1
            continue

        # 换行
        if char == "\n":
            index += 1
            line += 1
            column = 1
            continue

        # 分号注释，一直跳过到行尾
        if char == ";":
            while index < length and text[index] != "\n":
                index += 1
                column += 1
            continue

        # 左右括号
        if char in "()":
            tokens.append(
                Token(
                    value=char,
                    line=line,
                    column=column,
                )
            )
            index += 1
            column += 1
            continue

        # 双引号字符串
        if char == '"':
            start_line = line
            start_column = column

            index += 1
            column += 1

            buffer: list[str] = []
            closed = False

            while index < length:
                current = text[index]

                if current == '"':
                    closed = True
                    index += 1
                    column += 1
                    break

                if current == "\\":
                    if index + 1 >= length:
                        raise SExpressionParseError(
                            "字符串末尾存在不完整的转义符",
                            line,
                            column,
                        )

                    escaped = text[index + 1]

                    escape_map = {
                        '"': '"',
                        "\\": "\\",
                        "n": "\n",
                        "r": "\r",
                        "t": "\t",
                    }

                    if escaped in escape_map:
                        buffer.append(escape_map[escaped])
                    else:
                        # 未知转义保持原样，避免破坏Windows路径。
                        buffer.append("\\")
                        buffer.append(escaped)

                    index += 2
                    column += 2
                    continue

                if current == "\n":
                    buffer.append("\n")
                    index += 1
                    line += 1
                    column = 1
                    continue

                buffer.append(current)
                index += 1
                column += 1

            if not closed:
                raise SExpressionParseError(
                    "双引号字符串未闭合",
                    start_line,
                    start_column,
                )

            tokens.append(
                Token(
                    value="".join(buffer),
                    line=start_line,
                    column=start_column,
                )
            )
            continue

        # 普通原子
        start_index = index
        start_line = line
        start_column = column

        while index < length:
            current = text[index]

            if (
                current.isspace()
                or current in "()"
                or current == ";"
            ):
                break

            index += 1
            column += 1

        atom = text[start_index:index]

        if not atom:
            raise SExpressionParseError(
                f"无法识别字符：{text[index]!r}",
                line,
                column,
            )

        tokens.append(
            Token(
                value=atom,
                line=start_line,
                column=start_column,
            )
        )

    return tokens


def parse_sexpressions(text: str) -> list[SExpression]:
    """
    解析文本中的全部顶层S-expression。
    """
    tokens = tokenize_sexpr(text)
    token_index = 0

    def parse_one() -> SExpression:
        nonlocal token_index

        if token_index >= len(tokens):
            raise SExpressionParseError("表达式意外结束")

        token = tokens[token_index]

        if token.value == "(":
            token_index += 1
            result: list[SExpression] = []

            while True:
                if token_index >= len(tokens):
                    raise SExpressionParseError(
                        "左括号没有对应的右括号",
                        token.line,
                        token.column,
                    )

                current = tokens[token_index]

                if current.value == ")":
                    token_index += 1
                    return result

                result.append(parse_one())

        if token.value == ")":
            raise SExpressionParseError(
                "出现了没有对应左括号的右括号",
                token.line,
                token.column,
            )

        token_index += 1
        return token.value

    roots: list[SExpression] = []

    while token_index < len(tokens):
        roots.append(parse_one())

    return roots


def parse_sexpr(text: str) -> SExpression:
    """
    解析只包含一个顶层表达式的文本。

    KiCad导出的网表通常只有一个顶层(export ...)表达式。
    """
    roots = parse_sexpressions(text)

    if not roots:
        raise SExpressionParseError("文件中不存在S-expression")

    if len(roots) != 1:
        raise SExpressionParseError(
            f"预期只有一个顶层表达式，实际得到{len(roots)}个"
        )

    return roots[0]