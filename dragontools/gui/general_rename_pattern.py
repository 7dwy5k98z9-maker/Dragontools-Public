"""Compile literal and bounded regular-expression substitutions for filenames."""
import re

_REFERENCE = re.compile(r"\\(?:g<([^<>]+)>|([0-9]+)|(\\)|(.?))", re.DOTALL)
_MATCH_LIMITS = "(*LIMIT_MATCH=100000)(*LIMIT_DEPTH=1000)"


def _replacement_parts(text, expression):
    groups = expression.namedCaptureGroups()
    parts = []
    offset = 0
    for token in _REFERENCE.finditer(text):
        parts.append(text[offset:token.start()])
        name, number, escaped_slash, invalid = token.groups()
        if invalid is not None:
            raise ValueError(r"Rückverweise als \1 oder \g<name> angeben.")
        if escaped_slash:
            parts.append("\\")
        elif number or name.isdecimal() and name.isascii():
            index = int(number or name)
            if not 0 <= index < len(groups):
                raise ValueError(f"Gruppe {index} ist im Suchmuster nicht vorhanden.")
            parts.append(index)
        elif name not in groups:
            raise ValueError(f"Gruppe „{name}“ ist im Suchmuster nicht vorhanden.")
        else:
            parts.append(groups.index(name))
        offset = token.end()
    parts.append(text[offset:])
    return tuple(parts)


def _substitute_regex(text, expression, parts):
    matches = expression.globalMatch(text)
    encoded = text.encode("utf-16-le", errors="surrogatepass")
    output = []
    position = count = 0
    while matches.hasNext():
        match = matches.next()
        start, end = match.capturedStart() * 2, match.capturedEnd() * 2
        output.append(encoded[position:start].decode("utf-16-le", errors="surrogatepass"))
        output.extend(match.captured(part) if isinstance(part, int) else part for part in parts)
        position = end
        count += 1
    if not matches.isValid():
        raise ValueError("Das Suchmuster überschreitet das Limit für reguläre Ausdrücke.")
    output.append(encoded[position:].decode("utf-16-le", errors="surrogatepass"))
    return "".join(output), count


def compile_filename_substitution(search, replacement, *, regex, case_sensitive):
    if not search:
        raise ValueError("Bitte einen Suchtext oder ein Suchmuster eingeben.")
    if not regex:
        flags = 0 if case_sensitive else re.IGNORECASE
        literal = re.compile(re.escape(search), flags)
        return lambda text: literal.subn(lambda _match: replacement, text)

    from PyQt6.QtCore import QRegularExpression

    options = QRegularExpression.PatternOption.UseUnicodePropertiesOption
    if not case_sensitive:
        options |= QRegularExpression.PatternOption.CaseInsensitiveOption
    expression = QRegularExpression(_MATCH_LIMITS + search, options)
    if not expression.isValid():
        raise ValueError(f"Ungültiges Suchmuster: {expression.errorString()}")
    parts = _replacement_parts(replacement, expression)
    return lambda text: _substitute_regex(text, expression, parts)
