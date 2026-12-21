"""Finds every command name in a shell string, or refuses the string.

We only accept the part of shell syntax we fully understand. Anything whose
meaning could differ between this parser and /bin/sh is refused.
"""


class Unsupported(Exception):
    pass


def tokenize(src):
    """Return a list of ("word", text) and ("op", text)."""
    tokens, word, i, n = [], None, 0, len(src)

    def flush():
        nonlocal word
        if word is not None:
            tokens.append(("word", word))
            word = None

    def check_dollar(pos):
        if src[pos] == "`":
            raise Unsupported("command substitution is not allowed")
        if src[pos] == "$" and src[pos + 1:pos + 2] in ("(", "{", "[", "'", '"'):
            raise Unsupported(f"shell expansion '{src[pos:pos + 2]}' is not allowed")

    if "\0" in src:
        raise Unsupported("NUL byte in command")
    while i < n:
        c = src[i]
        if c == "'":
            end = src.find("'", i + 1)
            if end < 0:
                raise Unsupported("unterminated quote")
            word = (word or "") + src[i + 1:end]
            i = end + 1
        elif c == '"':
            word, i = word or "", i + 1
            while True:
                if i >= n:
                    raise Unsupported("unterminated quote")
                if src[i] == '"':
                    # "$" just before the closing quote is a literal dollar
                    break
                if src[i] == "\\" and src[i + 1:i + 2] in ("$", "`", '"', "\\"):
                    word, i = word + src[i + 1], i + 2
                    continue
                if src[i] == "\\" and src[i + 1:i + 2] == "\n":
                    raise Unsupported("line continuation is not allowed")
                if not (src[i] == "$" and src[i + 1:i + 2] in ("'", '"')):
                    check_dollar(i)
                word, i = word + src[i], i + 1
            i += 1
        elif c == "\\":
            if src[i + 1:i + 2] in ("", "\n"):
                raise Unsupported("line continuation is not allowed")
            word, i = (word or "") + src[i + 1], i + 2
        elif c in "$`":
            check_dollar(i)
            word, i = (word or "") + c, i + 1
        elif c == "#" and word is None:
            raise Unsupported("comments are not allowed")
        elif c in " \t":
            flush()
            i += 1
        elif c in "()":
            raise Unsupported("subshells and functions are not allowed")
        elif c in "\n;":
            flush()
            tokens.append(("op", ";"))
            i += 1
        elif c in "|&":
            flush()
            if src[i:i + 2] in ("||", "&&"):
                tokens.append(("op", src[i:i + 2]))
                i += 2
            elif c == "|":
                tokens.append(("op", "|"))
                i += 1
            else:
                raise Unsupported("background commands are not allowed")
        elif c in "<>":
            if src[i:i + 2] == "<<":
                raise Unsupported("here-documents are not allowed")
            if word is not None and word.isdigit():
                word = None  # a file descriptor number, as in 2>&1
            flush()
            i += 2 if src[i:i + 2] in (">>", ">&", "<&", ">|", "<>") else 1
            tokens.append(("op", "redirect"))
        else:
            word, i = (word or "") + c, i + 1
    flush()
    return tokens


def command_names(src):
    names, expect_command, skip_word = [], True, False
    for kind, text in tokenize(src):
        if kind == "op":
            if skip_word:
                raise Unsupported("redirect without a target")
            if text == "redirect":
                skip_word = True
            else:
                expect_command = True
        elif skip_word:
            skip_word = False
        elif expect_command:
            names.append(text)
            expect_command = False
    if skip_word:
        raise Unsupported("redirect without a target")
    if not names:
        raise Unsupported("no command found")
    return names
